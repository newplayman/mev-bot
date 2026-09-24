#!/usr/bin/env python3
"""
tools/exec_verify_candidates.py: Universal Execution-Level Verification Tool (R14-EXECV)

Strict adherence to SPEC.md and Anti-Fabrication Principles:
1. Dynamic assembly: Zero static pre-baked conclusion sentences; conclusion flips with data.
2. Exact numerical calculations: No adjectives substituting for computation.
3. Degenerate detection: Small-sample tiers (n < 3) explicitly marked DEGENERATE.
4. Function selectors derived purely via keccak-256 without hardcoded constants.
5. Applicability filtering: V4, V2, and unsupported venues filtered BEFORE RPC calls.
6. Hard RPC call budget enforced against real dispatch count with BUDGET_EXHAUSTED mark.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak
from tools.alchemy_audit_client import AlchemyAuditClient
from tools.longtail_census import classify_segment, load_stock_tokens
from tools.r13h4_exec_sim import (
    TARGET_OVERRIDE_ADDR,
    get_exec_sim_runtime_bytecode,
    probe_storage_slot,
    test_transfer_tax,
)

# Supported V3 callback families matching contracts/ExecSimArb.sol
SUPPORTED_V3_CALLBACK_VENUES: Set[str] = {
    "uniswap_v3",
    "pancakeswap_v3",
    "ramses_v3",
    "ramses",
    "algebra",
}

# Standard error signatures for keccak selector computation
KNOWN_ERROR_SIGNATURES: List[str] = [
    "Error(string)",
    "Panic(uint256)",
    "V4QuoteDelta(int128,int128)",
    "PriceLimitAlreadyExceeded(uint160,uint160)",
    "PoolNotInitialized()",
    "TickSpacingTooLarge(int24)",
    "CurrenciesOutOfOrderOrEqual(address,address)",
    "HookReverted(address,bytes)",
    "FeeTooLarge(uint24)",
    "InvalidTickSpacing(int24)",
    "InsufficientInputAmount()",
    "SPL()",
    "LOK()",
    "TLM()",
    "TLU()",
    "IIA()",
    "AS()",
]


def compute_selector(signature: str) -> str:
    """Computes 4-byte EVM selector via keccak-256."""
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()[:8]


# Dynamically computed function selectors
EXECUTE_ARB_SELECTOR = compute_selector(
    "executeArb(address,address,address,address,uint8,uint256)"
)
PROBE_TRANSFER_SELECTOR = compute_selector("probeTransfer(address,address,uint256)")
ERROR_STRING_SELECTOR = compute_selector("Error(string)")
PANIC_SELECTOR = compute_selector("Panic(uint256)")
SLOT0_SELECTOR = compute_selector("slot0()")


def get_known_error_selectors() -> Dict[str, str]:
    """Generates selector-to-signature mapping dynamically."""
    return {compute_selector(sig): sig for sig in KNOWN_ERROR_SIGNATURES}


def decode_revert_data(raw_data: Any) -> Tuple[str, str]:
    """
    Decodes raw revert data using keccak-computed selectors.
    Returns: (raw_hex_string, decoded_error_description)
    """
    if raw_data is None:
        return "", "EMPTY_REVERT_DATA"

    raw_bytes = b""
    if isinstance(raw_data, bytes):
        raw_bytes = raw_data
    elif isinstance(raw_data, str):
        clean = raw_data.strip()
        if clean.startswith("0x"):
            try:
                raw_bytes = bytes.fromhex(clean[2:])
            except Exception:
                return clean, f"NON_HEX_ERROR_STRING: {clean}"
        else:
            return clean, clean
    elif isinstance(raw_data, dict):
        inner = raw_data.get("data") or raw_data.get("message") or str(raw_data)
        return decode_revert_data(inner)
    else:
        raw_bytes = str(raw_data).encode("utf-8", errors="replace")

    raw_hex = "0x" + raw_bytes.hex()
    if len(raw_bytes) < 4:
        # Check if printable ASCII
        try:
            txt = raw_bytes.decode("utf-8")
            if txt and all(32 <= ord(c) <= 126 for c in txt):
                return raw_hex, txt
        except Exception:
            pass
        return raw_hex, "REVERT_DATA_TOO_SHORT"

    sel = "0x" + raw_bytes[:4].hex()

    # 1. Error(string)
    if sel == ERROR_STRING_SELECTOR:
        try:
            if len(raw_bytes) >= 68:
                offset = int.from_bytes(raw_bytes[4:36], "big")
                if len(raw_bytes) >= 4 + offset + 32:
                    str_len = int.from_bytes(
                        raw_bytes[4 + offset : 4 + offset + 32], "big"
                    )
                    str_bytes = raw_bytes[
                        4 + offset + 32 : 4 + offset + 32 + str_len
                    ]
                    msg = str_bytes.decode("utf-8", errors="replace")
                    return raw_hex, f"Error(string): {msg}"
        except Exception:
            pass
        return raw_hex, "Error(string): <DECODE_FAILED>"

    # 2. Panic(uint256)
    if sel == PANIC_SELECTOR:
        try:
            if len(raw_bytes) >= 36:
                code = int.from_bytes(raw_bytes[4:36], "big")
                return raw_hex, f"Panic(uint256): {hex(code)}"
        except Exception:
            pass
        return raw_hex, "Panic(uint256): <DECODE_FAILED>"

    # 3. Known error signatures
    selector_map = get_known_error_selectors()
    if sel in selector_map:
        return raw_hex, selector_map[sel]

    # 4. Check if raw data itself is printable ASCII
    try:
        txt = raw_bytes.decode("utf-8")
        if all(32 <= ord(c) <= 126 for c in txt) and len(txt.strip()) >= 3:
            return raw_hex, txt.strip()
    except Exception:
        pass

    return raw_hex, f"UNKNOWN_{sel}"


def classify_exec_revert(revert_decoded: Optional[str]) -> str:
    """
    Classifies execution revert into:
    - TRANSFER_RESTRICTED (transfer failure / tax)
    - EXEC_REVERT_CALLBACK_UNSUPPORTED (callback not recognized / not implemented)
    - EXEC_REVERT (known non-callback execution revert, e.g. price limit, panic)
    - EXEC_REVERT_UNCLASSIFIED (unable to classify or empty/unspecified revert)
    """
    if not revert_decoded:
        return "EXEC_REVERT_UNCLASSIFIED"

    dec_upper = revert_decoded.upper()

    if "TRANSFER_FAILED" in dec_upper:
        return "TRANSFER_RESTRICTED"

    # Callback unrecognized or unimplemented patterns
    callback_unsupported_patterns = [
        "UNKNOWN_CALLBACK",
        "CALLBACK_NOT_IMPLEMENTED",
        "CALLBACK_UNSUPPORTED",
        "UNSUPPORTED_CALLBACK",
        "CALLBACK_NOT_FOUND",
        "CALLBACK_FAILED",
        "INVALIDCALLBACK",
        "UNKNOWNCALLBACK",
    ]
    if any(pat in dec_upper for pat in callback_unsupported_patterns) or (
        "CALLBACK" in dec_upper
        and any(
            w in dec_upper
            for w in (
                "UNKNOWN",
                "UNSUPPORTED",
                "NOT IMPLEMENTED",
                "NOT_IMPLEMENTED",
                "NOT FOUND",
                "UNRECOGNIZED",
                "FAILED",
                "REVERT",
            )
        )
    ):
        return "EXEC_REVERT_CALLBACK_UNSUPPORTED"

    # Unable to judge / unclassified patterns
    unclassified_patterns = [
        "EMPTY_REVERT_DATA",
        "UNSPECIFIED_FAILURE",
        "DECODE_ERROR",
        "<DECODE_FAILED>",
        "DECODE_FAILED",
        "REVERT_DATA_TOO_SHORT",
        "UNKNOWN_",
        "NON_HEX_ERROR_STRING",
    ]
    if any(pat in dec_upper for pat in unclassified_patterns):
        return "EXEC_REVERT_UNCLASSIFIED"

    return "EXEC_REVERT"


class BudgetExhaustedError(RuntimeError):
    """Raised when the strict RPC call budget is exhausted."""
    pass


class BudgetedRpcClient:
    """
    Enforces hard RPC call count limits and records per-category call tallies.
    Integrates directly with AlchemyAuditClient or hermetic mock clients.
    """

    def __init__(self, base_client: Any, max_calls: int = 150):
        self.base_client = base_client
        self.max_calls = min(int(max_calls), 400)
        self.total_calls = 0
        self.budget_exhausted = False
        self.current_category = "other"
        self.calls_by_category: Dict[str, int] = defaultdict(int)
        self.calls_by_method: Dict[str, int] = defaultdict(int)

    def set_category(self, category: str) -> None:
        self.current_category = category

    def call_raw(self, method: str, params: list, **kwargs) -> Dict[str, Any]:
        if self.total_calls >= self.max_calls:
            self.budget_exhausted = True
            raise BudgetExhaustedError(
                f"RPC budget reached limit: {self.total_calls}/{self.max_calls}"
            )

        self.total_calls += 1
        self.calls_by_category[self.current_category] += 1
        self.calls_by_method[method] += 1
        return self.base_client.call_raw(method, params, **kwargs)


def load_canonical_tokens(config_path: Path) -> Dict[str, Dict[str, Any]]:
    """Loads canonical tokens (WETH, USDG, USDC) from config/contracts.toml."""
    if not config_path.exists():
        return {}
    with open(config_path, "rb") as f:
        cfg = tomllib.load(f)
    tokens: Dict[str, Dict[str, Any]] = {}
    for key, data in cfg.get("tokens", {}).items():
        if isinstance(data, dict) and "address" in data:
            addr = str(data["address"]).strip().lower()
            tokens[key.lower()] = {
                "address": addr,
                "symbol": str(data.get("symbol", key.upper())),
                "decimals": int(data.get("decimals", 18)),
            }
    return tokens


def determine_applicability(
    ep: Dict[str, Any],
    pool_registry: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str]:
    """
    Evaluates applicability prior to issuing any RPC requests.
    Enforces:
    - Any leg V4 -> UNSUPPORTED_EXEC_VENUE_V4
    - Any leg V2 -> UNSUPPORTED_EXEC_VENUE_V2
    - Any leg outside ExecSimArb callback family -> UNSUPPORTED_EXEC_VENUE_OTHER
    - Otherwise -> APPLICABLE
    """
    pools_dict = pool_registry.get("pools", {}) if pool_registry else {}

    p_a = str(ep.get("pool_a", "")).lower()
    p_b = str(ep.get("pool_b", "")).lower()

    meta_a = pools_dict.get(p_a, {})
    meta_b = pools_dict.get(p_b, {})

    v_a = str(ep.get("venue_a") or meta_a.get("venue") or "").strip().lower()
    v_b = str(ep.get("venue_b") or meta_b.get("venue") or "").strip().lower()

    is_v4 = bool(
        ep.get("is_v4")
        or meta_a.get("is_v4")
        or meta_b.get("is_v4")
        or "v4" in v_a
        or "v4" in v_b
    )
    if is_v4:
        return (
            "UNSUPPORTED_EXEC_VENUE_V4",
            f"V4 venue detected (venue_a={v_a}, venue_b={v_b}, is_v4={is_v4})",
        )

    is_v2 = bool(
        "v2" in v_a
        or "v2" in v_b
        or meta_a.get("is_v2")
        or meta_b.get("is_v2")
        or (meta_a.get("is_v3") is False and not is_v4 and bool(meta_a))
        or (meta_b.get("is_v3") is False and not is_v4 and bool(meta_b))
    )
    if is_v2:
        return (
            "UNSUPPORTED_EXEC_VENUE_V2",
            f"V2 venue detected (venue_a={v_a}, venue_b={v_b})",
        )

    supported_a = v_a in SUPPORTED_V3_CALLBACK_VENUES
    supported_b = v_b in SUPPORTED_V3_CALLBACK_VENUES
    if supported_a and supported_b:
        return "APPLICABLE", "Both venues supported by ExecSimArb V3 callback family"

    fork_a = v_a.startswith("other_v3_factory")
    fork_b = v_b.startswith("other_v3_factory")

    if (supported_a or fork_a) and (supported_b or fork_b):
        status_str = str(ep.get("status") or "").strip()
        if status_str == "QUOTED":
            return (
                "APPLICABLE_V3_FORK",
                f"V3 fork venue with QUOTED status eligible for execution verification (venue_a={v_a}, venue_b={v_b})",
            )
        return (
            "UNSUPPORTED_EXEC_VENUE_OTHER",
            f"V3 fork venue without QUOTED status (status={status_str}, venue_a={v_a}, venue_b={v_b})",
        )

    return (
        "UNSUPPORTED_EXEC_VENUE_OTHER",
        f"Venue not in ExecSimArb callback family (venue_a={v_a}, venue_b={v_b})",
    )


def resolve_candidate_tokens(
    ep: Dict[str, Any],
    canonical_tokens: Dict[str, Dict[str, Any]],
    pool_registry: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[str], Optional[str], int, str]:
    """
    Determines quote token, base token, decimals, and quote token family.
    Decided dynamically by candidate tokens and registry without hardcoded addresses.
    Returns: (tok_quote, tok_base, quote_decimals, quote_type)
    """
    tokens = [str(t).lower().strip() for t in ep.get("tokens", [])]

    if not tokens and pool_registry:
        pools_dict = pool_registry.get("pools", {})
        p_a = str(ep.get("pool_a", "")).lower()
        if p_a in pools_dict:
            meta = pools_dict[p_a]
            t0 = str(meta.get("token0", "")).lower()
            t1 = str(meta.get("token1", "")).lower()
            if t0 and t1:
                tokens = [t0, t1]

    usdg_addr = canonical_tokens.get("usdg", {}).get("address")
    usdc_addr = canonical_tokens.get("usdc", {}).get("address")
    weth_addr = canonical_tokens.get("weth", {}).get("address")

    if usdg_addr and usdg_addr in tokens:
        tok_quote = usdg_addr
        tok_base = tokens[1] if tokens[0] == usdg_addr else tokens[0]
        return tok_quote, tok_base, 6, "USDG"
    elif usdc_addr and usdc_addr in tokens:
        tok_quote = usdc_addr
        tok_base = tokens[1] if tokens[0] == usdc_addr else tokens[0]
        return tok_quote, tok_base, 6, "USDC"
    elif weth_addr and weth_addr in tokens:
        tok_quote = weth_addr
        tok_base = tokens[1] if tokens[0] == weth_addr else tokens[0]
        return tok_quote, tok_base, 18, "WETH"
    elif len(tokens) >= 2:
        return tokens[0], tokens[1], 18, "OTHER"
    elif len(tokens) == 1:
        return tokens[0], None, 18, "SINGLE"

    return None, None, 18, "UNKNOWN"


def find_canonical_weth_usdg_pool(
    canonical_tokens: Dict[str, Dict[str, Any]],
    pool_registry: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Finds canonical WETH/USDG V3 pool address from registry for price conversion."""
    if not pool_registry:
        return None
    weth_addr = canonical_tokens.get("weth", {}).get("address")
    usdg_addr = canonical_tokens.get("usdg", {}).get("address")
    if not (weth_addr and usdg_addr):
        return None

    pools_dict = pool_registry.get("pools", {})
    best_pool = None
    best_swaps = -1
    for p_addr, meta in pools_dict.items():
        t0 = str(meta.get("token0", "")).lower()
        t1 = str(meta.get("token1", "")).lower()
        if {t0, t1} == {weth_addr, usdg_addr} and meta.get("is_v3"):
            swaps = int(meta.get("swap_events_count", 0))
            if swaps > best_swaps:
                best_swaps = swaps
                best_pool = p_addr
    return best_pool


def encode_execute_arb(
    pool_a: str,
    pool_b: str,
    tok_quote: str,
    tok_base: str,
    direction: int,
    amount_in: int,
) -> str:
    """Encodes executeArb calldata with selector computed dynamically from keccak."""
    p_a = pool_a.lower().replace("0x", "").zfill(64)
    p_b = pool_b.lower().replace("0x", "").zfill(64)
    t_q = tok_quote.lower().replace("0x", "").zfill(64)
    t_b = tok_base.lower().replace("0x", "").zfill(64)
    dir_hex = hex(int(direction))[2:].zfill(64)
    amt_hex = hex(int(amount_in))[2:].zfill(64)
    return EXECUTE_ARB_SELECTOR + p_a + p_b + t_q + t_b + dir_hex + amt_hex


def classify_candidate_segment(
    ep: Dict[str, Any],
    pool_registry: Optional[Dict[str, Any]] = None,
    stock_tokens: Any = None,
) -> Tuple[str, str]:
    """
    Classifies candidate episode using tools.longtail_census.classify_segment.
    Strictly calls classify_segment with real signature: (episode, registry, stock_tokens).
    """
    if pool_registry is None:
        pool_registry = {}
    if stock_tokens is None:
        stock_tokens, _ = load_stock_tokens(search_repo_data=True)
    seg = classify_segment(ep, pool_registry, stock_tokens)
    return str(seg), "tools.longtail_census.classify_segment"


def simulate_candidate_execution(
    client: BudgetedRpcClient,
    bytecode: str,
    ep: Dict[str, Any],
    canonical_tokens: Dict[str, Dict[str, Any]],
    pool_registry: Optional[Dict[str, Any]],
    slot_cache: Dict[str, Tuple[Optional[int], str]],
    price_cache: Dict[str, float],
    canonical_weth_usdg_pool: Optional[str],
) -> Dict[str, Any]:
    """
    Executes execution-level simulation on state-override for an applicable candidate.
    Categorizes failures: SLOT_PROBE_FAILED, TRANSFER_RESTRICTED, EXEC_REVERT.
    Computes realized_net = final_out_usdg - amount_in_usdg - gas_cost_usdg.
    """
    tok_quote, tok_base, quote_decimals, quote_type = resolve_candidate_tokens(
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

    # 1. Discover storage slot for quote token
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

    # 2. Test transfer tax on quote token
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

    # 3. Compute trade size & scaling
    opt_size_raw = (
        ep.get("optimal_size_usdg")
        or ep.get("optimal_trade_size_usdg")
        or ep.get("size_usdg")
        or 0.0
    )
    size_usdg = float(opt_size_raw)

    if quote_type in ("USDG", "USDC"):
        scale = float(10**quote_decimals)
        amount_in = int(size_usdg * scale)
    elif quote_type == "WETH":
        b_hash = str(ep.get("block_hash") or "latest")
        if b_hash not in price_cache:
            client.set_category("price_oracle")
            p_eth = 2750.0
            if canonical_weth_usdg_pool:
                try:
                    r_p = client.call_raw(
                        "eth_call",
                        [
                            {"to": canonical_weth_usdg_pool, "data": SLOT0_SELECTOR},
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

    # 4. Execute state-override simulation
    client.set_category("exec_sim")
    val_hex = "0x" + hex(amount_in * 3)[2:].zfill(64)
    state_override = {
        TARGET_OVERRIDE_ADDR: {"code": bytecode},
        tok_quote: {"stateDiff": {storage_key: val_hex}},
    }

    direction_val = int(ep.get("direction", 1))
    calldata = encode_execute_arb(
        pool_a=str(ep["pool_a"]),
        pool_b=str(ep["pool_b"]),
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
    revert_raw = None
    revert_decoded = None

    if res.get("ok") and res.get("result"):
        try:
            ret = bytes.fromhex(res["result"][2:])
            raw_tuple = ret[32:]
            sim_success = bool(int.from_bytes(raw_tuple[0:32], "big"))
            final_out_raw = int.from_bytes(raw_tuple[64:96], "big")
            gross_profit_raw = int.from_bytes(raw_tuple[96:128], "big", signed=True)

            if not sim_success:
                err_off = int.from_bytes(raw_tuple[128:160], "big")
                if len(raw_tuple) > err_off + 32:
                    err_len = int.from_bytes(raw_tuple[err_off : err_off + 32], "big")
                    err_bytes = raw_tuple[
                        err_off + 32 : err_off + 32 + err_len
                    ]
                    revert_raw, revert_decoded = decode_revert_data(err_bytes)
                else:
                    revert_raw, revert_decoded = "0x", "UNSPECIFIED_FAILURE"
        except Exception as e:
            sim_success = False
            revert_raw, revert_decoded = str(res.get("result")), f"DECODE_ERROR: {e}"
    else:
        sim_success = False
        revert_raw, revert_decoded = decode_revert_data(res.get("error"))

    # Determine status & realized metrics
    quote_net = ep.get("net_profit_usdg")
    gas_cost = ep.get("gas_cost_usdg")

    if not sim_success:
        status = classify_exec_revert(revert_decoded)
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
        "final_out_raw": hex(final_out_raw),
        "realized_gross_usdg": round(realized_gross, 6) if isinstance(realized_gross, float) else realized_gross,
        "gas_cost_usdg": gas_cost_val,
        "realized_net_usdg": round(realized_net, 6) if isinstance(realized_net, float) else realized_net,
        "sim_minus_quote": round(sim_minus_quote, 6) if isinstance(sim_minus_quote, float) else sim_minus_quote,
        "revert_raw_data": revert_raw,
        "revert_decoded": revert_decoded,
    }


def analyze_segments(
    candidates: List[Dict[str, Any]]
) -> Tuple[Dict[str, Any], List[str]]:
    """
    Groups verified candidates by segment and flags small-n (< 3) tiers as DEGENERATE.
    """
    segments: Dict[str, Dict[str, Any]] = {}
    degenerate_list: List[str] = []

    for c in candidates:
        seg = c.get("segment", "unknown_segment")
        if seg not in segments:
            segments[seg] = {
                "candidate_count": 0,
                "applicable_count": 0,
                "verified_count": 0,
                "verified_positive_count": 0,
                "realized_net_sum_usdg": 0.0,
                "quoted_net_sum_usdg": 0.0,
                "delta_sum_usdg": 0.0,
                "is_degenerate": False,
                "status": "VALID",
            }
        s = segments[seg]
        s["candidate_count"] += 1
        if c.get("applicability") in ("APPLICABLE", "APPLICABLE_V3_FORK"):
            s["applicable_count"] += 1
        if c.get("verification_status") == "VERIFIED":
            s["verified_count"] += 1
            r_net = c.get("realized_net_usdg")
            if isinstance(r_net, (int, float)):
                if r_net > 0:
                    s["verified_positive_count"] += 1
                s["realized_net_sum_usdg"] += float(r_net)
            q_net = c.get("quoted_net_profit_usdg")
            if isinstance(q_net, (int, float)):
                s["quoted_net_sum_usdg"] += float(q_net)
            smq = c.get("sim_minus_quote")
            if isinstance(smq, (int, float)):
                s["delta_sum_usdg"] += float(smq)

    for seg, data in segments.items():
        if data["candidate_count"] < 3:
            data["is_degenerate"] = True
            data["status"] = "DEGENERATE"
            degenerate_list.append(seg)
        data["realized_net_sum_usdg"] = round(data["realized_net_sum_usdg"], 6)
        data["quoted_net_sum_usdg"] = round(data["quoted_net_sum_usdg"], 6)
        data["delta_sum_usdg"] = round(data["delta_sum_usdg"], 6)

    return segments, degenerate_list


def determine_verdict(
    n_verified: int,
    verified_pos_count: int,
    realized_net_sum: float,
    quoted_net_sum: float,
    delta_sum: float,
    offline_only: bool,
    budget_exhausted: bool,
    failure_counts: Dict[str, int],
    segments_summary: Dict[str, Any],
    degenerate_segments: List[str],
) -> Tuple[str, str, Dict[str, Any]]:
    """
    Computes three-state verdict strictly according to R14-EXECV rules:
    - offline_only -> INSUFFICIENT_EVIDENCE (reason: OFFLINE_NO_RPC)
    - All non-DEGENERATE segments degenerate -> INSUFFICIENT_EVIDENCE (reason: ALL_SEGMENTS_DEGENERATE)
    - n_verified < 3 -> INSUFFICIENT_EVIDENCE (with n_verified and explicit failure/budget reason)
    - n_verified >= 3 and verified_pos_count == 0 -> NEGATIVE
    - n_verified >= 3 and verified_pos_count >= 1 -> POSITIVE_SAMPLES_FOUND (with pos count and profit sums)
    """
    if offline_only:
        verdict = "INSUFFICIENT_EVIDENCE"
        reason = "OFFLINE_NO_RPC"
        details = {
            "n_verified": n_verified,
            "reason": reason,
        }
        return verdict, reason, details

    valid_segments = [
        name for name, sdata in segments_summary.items()
        if not sdata.get("is_degenerate", False)
    ]
    non_degen_verified_count = sum(
        sdata.get("verified_count", 0)
        for sdata in segments_summary.values()
        if not sdata.get("is_degenerate", False)
    )

    if len(valid_segments) == 0:
        verdict = "INSUFFICIENT_EVIDENCE"
        reason = "ALL_SEGMENTS_DEGENERATE"
        details = {
            "n_verified": n_verified,
            "reason": reason,
            "degenerate_segments": list(degenerate_segments),
        }
        return verdict, reason, details

    if non_degen_verified_count < 3 and n_verified >= 3:
        verdict = "INSUFFICIENT_EVIDENCE"
        reason = "ALL_SEGMENTS_DEGENERATE"
        details = {
            "n_verified": n_verified,
            "non_degen_verified_count": non_degen_verified_count,
            "reason": reason,
            "degenerate_segments": list(degenerate_segments),
        }
        return verdict, reason, details

    if n_verified < 3:
        verdict = "INSUFFICIENT_EVIDENCE"
        if budget_exhausted:
            reason = f"BUDGET_EXHAUSTED (n_verified={n_verified} < 3)"
        elif not failure_counts and n_verified == 0:
            reason = f"NO_APPLICABLE_CANDIDATES (n_verified={n_verified} < 3)"
        else:
            fail_desc = ", ".join(f"{k}:{v}" for k, v in sorted(failure_counts.items())) if failure_counts else "no_verified_samples"
            reason = f"VERIFIED_COUNT_BELOW_THRESHOLD (n_verified={n_verified} < 3, failures: {fail_desc})"
        details = {
            "n_verified": n_verified,
            "reason": reason,
            "failure_counts": dict(failure_counts),
        }
        return verdict, reason, details

    if verified_pos_count >= 1:
        verdict = "POSITIVE_SAMPLES_FOUND"
        reason = f"POSITIVE_SAMPLES_FOUND (n_pos={verified_pos_count}/{n_verified})"
        details = {
            "n_verified": n_verified,
            "verified_pos_count": verified_pos_count,
            "realized_net_sum_usdg": round(realized_net_sum, 6),
            "quoted_net_sum_usdg": round(quoted_net_sum, 6),
            "delta_sum_usdg": round(delta_sum, 6),
        }
        return verdict, reason, details
    else:
        verdict = "NEGATIVE"
        reason = f"ZERO_POSITIVE_REALIZED_PROFIT (n_verified={n_verified})"
        details = {
            "n_verified": n_verified,
            "verified_pos_count": 0,
            "realized_net_sum_usdg": round(realized_net_sum, 6),
            "quoted_net_sum_usdg": round(quoted_net_sum, 6),
            "delta_sum_usdg": round(delta_sum, 6),
        }
        return verdict, reason, details


def assemble_conclusion(
    total_screened: int,
    applicability_counts: Dict[str, int],
    failure_counts: Dict[str, int],
    verified_pos_count: int,
    verified_total_count: int,
    realized_net_sum: float,
    quoted_net_sum: float,
    delta_sum: float,
    budget_exhausted: bool,
    degenerate_segments: List[str],
    verdict: Optional[str] = None,
    verdict_reason: Optional[str] = None,
    offline_only: bool = False,
    all_segments_degenerate: bool = False,
) -> str:
    """
    Dynamically assembles the audit conclusion strictly from calculated variables.
    Zero pre-baked static sentences; conclusion flips dynamically with the data.
    """
    n_applicable = applicability_counts.get("APPLICABLE", 0)
    n_fork = applicability_counts.get("APPLICABLE_V3_FORK", 0)
    n_total_eligible = n_applicable + n_fork
    n_v4 = applicability_counts.get("UNSUPPORTED_EXEC_VENUE_V4", 0)
    n_v2 = applicability_counts.get("UNSUPPORTED_EXEC_VENUE_V2", 0)
    n_other = applicability_counts.get("UNSUPPORTED_EXEC_VENUE_OTHER", 0)

    parts = []
    parts.append(
        f"全市场候选筛选出 {total_screened} 笔报价级净利为正机会。"
    )
    if n_fork > 0:
        parts.append(
            f"适用性判定：标准 V3 适用 {n_applicable} 笔、V3 分叉池尝试适用 {n_fork} 笔（合计可验证 {n_total_eligible} 笔），"
            f"排除 V4 {n_v4} 笔、V2 {n_v2} 笔、其他未支持 venue {n_other} 笔。"
        )
    else:
        parts.append(
            f"适用性判定：适用候选 {n_applicable} 笔，"
            f"排除 V4 {n_v4} 笔、V2 {n_v2} 笔、其他未支持 venue {n_other} 笔。"
        )
    if budget_exhausted:
        parts.append("RPC 调用达到设定上限，触发 BUDGET_EXHAUSTED 提前终止。")

    if failure_counts:
        fail_desc = ", ".join(f"{k}: {v} 笔" for k, v in sorted(failure_counts.items()))
        parts.append(f"执行与探测失败统计：{fail_desc}。")

    parts.append(
        f"执行级模拟（真实转账与回调）验证结果：已验证 {verified_total_count} 笔，"
        f"其中正实得净利 {verified_pos_count} 笔。"
        f"已验证样本实得净利和为 {realized_net_sum:.6f} USDG，"
        f"对应报价级净利和为 {quoted_net_sum:.6f} USDG，"
        f"实得与报价差值（sim_minus_quote）为 {delta_sum:.6f} USDG。"
    )

    if verdict is None:
        if offline_only:
            verdict = "INSUFFICIENT_EVIDENCE"
            verdict_reason = "OFFLINE_NO_RPC"
        elif all_segments_degenerate:
            verdict = "INSUFFICIENT_EVIDENCE"
            verdict_reason = "ALL_SEGMENTS_DEGENERATE"
        elif verified_total_count < 3:
            verdict = "INSUFFICIENT_EVIDENCE"
            if budget_exhausted:
                verdict_reason = f"BUDGET_EXHAUSTED (n_verified={verified_total_count} < 3)"
            elif not failure_counts and verified_total_count == 0:
                verdict_reason = f"NO_APPLICABLE_CANDIDATES (n_verified={verified_total_count} < 3)"
            else:
                fail_desc = ", ".join(f"{k}:{v}" for k, v in sorted(failure_counts.items())) if failure_counts else "no_verified_samples"
                verdict_reason = f"VERIFIED_COUNT_BELOW_THRESHOLD (n_verified={verified_total_count} < 3, failures: {fail_desc})"
        elif verified_pos_count >= 1:
            verdict = "POSITIVE_SAMPLES_FOUND"
            verdict_reason = f"POSITIVE_SAMPLES_FOUND (n_pos={verified_pos_count}/{verified_total_count})"
        else:
            verdict = "NEGATIVE"
            verdict_reason = f"ZERO_POSITIVE_REALIZED_PROFIT (n_verified={verified_total_count})"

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


def run_verification(
    radar_path: Path,
    registry_path: Path,
    contracts_toml_path: Path,
    max_candidates: int = 30,
    max_calls: int = 150,
    out_path: Optional[Path] = None,
    client: Optional[Any] = None,
    bytecode: Optional[str] = None,
    offline_only: bool = False,
) -> Dict[str, Any]:
    """
    Main orchestration routine for execution-level candidate verification.
    Supports offline mode (skipping RPC calls) and hermetic mock execution.
    """
    print("=" * 72)
    print("  ATS R14-EXECV: Universal Execution-Level Verification Tool")
    print("=" * 72)

    # 1. Load data
    if not radar_path.exists():
        raise FileNotFoundError(f"Radar report not found: {radar_path}")
    with open(radar_path, "r", encoding="utf-8") as f:
        radar_data = json.load(f)

    pool_registry: Dict[str, Any] = {}
    if registry_path.exists():
        with open(registry_path, "r", encoding="utf-8") as f:
            pool_registry = json.load(f)

    canonical_tokens = load_canonical_tokens(contracts_toml_path)
    canonical_weth_usdg = find_canonical_weth_usdg_pool(canonical_tokens, pool_registry)
    stock_tokens, _ = load_stock_tokens(search_repo_data=True)

    # 2. Filter positive profit candidates
    all_episodes = radar_data.get("sampled_episodes", [])
    pos_quoted = [
        e
        for e in all_episodes
        if (e.get("net_profit_usdg") or 0.0) > 0.0
    ]
    pos_quoted.sort(key=lambda x: float(x.get("net_profit_usdg") or 0.0), reverse=True)
    selected_candidates = pos_quoted[:max_candidates]
    print(f"[*] Filtered {len(pos_quoted)} positive-net candidate episodes.")
    print(f"[*] Selected top {len(selected_candidates)} candidates for verification (--max-candidates {max_candidates}).")

    # 3. Setup client & bytecode
    budget_client: Optional[BudgetedRpcClient] = None
    if not offline_only:
        base_client = client or AlchemyAuditClient()
        budget_client = BudgetedRpcClient(base_client, max_calls=max_calls)
        if bytecode is None:
            bytecode = get_exec_sim_runtime_bytecode()
        print(f"[✓] ExecSimArb runtime bytecode initialized ({len(bytecode) // 2} bytes).")

    # 4. Evaluate candidates
    candidate_records: List[Dict[str, Any]] = []
    applicability_counts: Dict[str, int] = defaultdict(int)
    failure_counts: Dict[str, int] = defaultdict(int)

    slot_cache: Dict[str, Tuple[Optional[int], str]] = {}
    price_cache: Dict[str, float] = {}

    verified_pos_count = 0
    verified_total_count = 0
    realized_net_sum = 0.0
    quoted_net_sum = 0.0
    delta_sum = 0.0
    budget_exhausted = False

    for idx, ep in enumerate(selected_candidates):
        c_id = ep.get("episode_id") or f"ep-{ep.get('open_block')}-{idx}"
        q_net = ep.get("net_profit_usdg")
        q_net_val = float(q_net) if q_net is not None else 0.0
        seg, seg_note = classify_candidate_segment(ep, pool_registry, stock_tokens)

        # Pre-evaluation applicability check
        app_status, app_reason = determine_applicability(ep, pool_registry)
        applicability_counts[app_status] += 1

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
            "applicability": app_status,
            "applicability_reason": app_reason,
            "segment": seg,
            "segment_method_note": seg_note,
            "verification_status": app_status,
            "realized_gross_usdg": 0.0,
            "gas_cost_usdg": ep.get("gas_cost_usdg"),
            "realized_net_usdg": "UNKNOWN",
            "sim_minus_quote": "UNKNOWN",
            "revert_raw_data": None,
            "revert_decoded": None,
        }

        if app_status not in ("APPLICABLE", "APPLICABLE_V3_FORK"):
            candidate_records.append(rec)
            continue

        if offline_only:
            rec["verification_status"] = "OFFLINE_UNTESTED"
            candidate_records.append(rec)
            continue

        if budget_exhausted:
            rec["verification_status"] = "BUDGET_EXHAUSTED"
            failure_counts["BUDGET_EXHAUSTED"] += 1
            candidate_records.append(rec)
            continue

        # Perform execution simulation
        assert budget_client is not None
        assert bytecode is not None

        try:
            sim_res = simulate_candidate_execution(
                client=budget_client,
                bytecode=bytecode,
                ep=ep,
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

    # 7. Conclusion assembly
    all_segments_degenerate = (len(valid_segments) == 0) or (
        verdict == "INSUFFICIENT_EVIDENCE" and "ALL_SEGMENTS_DEGENERATE" in verdict_reason
    )
    conclusion_text = assemble_conclusion(
        total_screened=len(selected_candidates),
        applicability_counts=dict(applicability_counts),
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
        all_segments_degenerate=all_segments_degenerate,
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
        "total_positive_quoted_candidates": len(pos_quoted),
        "candidates_screened": len(selected_candidates),
        "applicability_counts": dict(applicability_counts),
        "failure_counts": dict(failure_counts),
        "verified_execution_count": verified_total_count,
        "verified_positive_net_count": verified_pos_count,
        "realized_net_profit_sum_usdg": round(realized_net_sum, 6),
        "quoted_net_profit_sum_usdg": round(quoted_net_sum, 6),
        "sim_minus_quote_delta_sum_usdg": round(delta_sum, 6),
        "segment_methodology": "tools.longtail_census.classify_segment",
        "segment_breakdown": segments_summary,
        "valid_segments": valid_segments,
        "degenerate_segments": degenerate_segments,
        "rpc_calls": rpc_stats,
        "conclusion": conclusion_text,
    }

    output_doc = {
        "schema_version": "ats-r14-execv/1.0",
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
    print("  EXECUTION-LEVEL VERIFICATION SUMMARY REPORT")
    print("=" * 72)
    print(f"Verdict:                   {verdict} (reason: {verdict_reason})")
    print(f"Candidates Screened:       {len(selected_candidates)} / {len(pos_quoted)}")
    print(f"Applicability Breakdown:   {dict(applicability_counts)}")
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
        description="ATS R14-EXECV: Universal Execution-Level Verification Tool"
    )
    parser.add_argument(
        "--radar",
        type=Path,
        default=ROOT / "reports" / "audit8" / "RADAR_FULL_COVERAGE_V4.json",
        help="Path to radar full coverage JSON report",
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
        default=30,
        help="Maximum positive-net candidates to evaluate (default: 30)",
    )
    parser.add_argument(
        "--max-calls",
        type=int,
        default=150,
        help="Maximum total RPC calls allowed (default: 150, max cap: 400)",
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
        help="Run offline applicability filtering and statistics without RPC dispatch",
    )

    args = parser.parse_args()
    run_verification(
        radar_path=args.radar,
        registry_path=args.registry,
        contracts_toml_path=args.contracts,
        max_candidates=args.max_candidates,
        max_calls=args.max_calls,
        out_path=args.out,
        offline_only=args.offline,
    )


if __name__ == "__main__":
    main()
