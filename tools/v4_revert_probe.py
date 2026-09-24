#!/usr/bin/env python3
"""
tools/v4_revert_probe.py: Uniswap V4 Quoter Revert Diagnostic Probe (R14-V4 Task 3 R2)

Diagnostic script (WRITE ONLY, NOT EXECUTED DURING AUDIT BUILD):
- Performs state-override eth_call queries using AlchemyAuditClient.
- Routes through rate-limited, audit-logged client (RPC_REQUEST_AUDIT.jsonl).
- Dynamically computes all function and error selectors via Crypto.Hash.keccak.
- Enforces strict call caps: default 20, hard cap 50 (counted per eth_call).
- Side-by-side execution: direct_leg (quoteLeg) vs roundtrip_old vs roundtrip_fixed.
- Zero private keys, zero transaction signing, zero broadcast.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak

from tools.alchemy_audit_client import AlchemyAuditClient
from tools.solc_resolver import resolve_solc

STATE_OVERRIDE_ADDR = "0x0000000000000000000000000000000000004663".lower()
POOL_MANAGER_ADDR = "0x8366a39cc670b4001a1121b8f6a443a643e40951".lower()
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()
USDC_ADDR = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326".lower()
ZERO_ADDR = "0x0000000000000000000000000000000000000000".lower()

KNOWN_TOKEN_DECIMALS: Dict[str, int] = {
    ZERO_ADDR: 18,
    WETH_ADDR: 18,
    USDG_ADDR: 6,
    USDC_ADDR: 6,
    "0x0b2c639c533813f4aa9d7837caf62653d097ff85".lower(): 6,
}


def calc_selector(sig: str) -> str:
    """Calculates 4-byte EVM function or error selector at runtime from signature string."""
    k = keccak.new(digest_bits=256)
    k.update(sig.encode("utf-8"))
    return "0x" + k.hexdigest()[:8]


# Dynamically register EVM and Uniswap V4 error signatures (no hardcoded 4-byte hex selectors)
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
]
KNOWN_ERROR_SELECTORS: Dict[str, str] = {
    calc_selector(sig): sig for sig in KNOWN_ERROR_SIGNATURES
}


def normalize_token_addr(addr: str) -> str:
    norm = addr.lower().strip()
    return WETH_ADDR if norm == ZERO_ADDR else norm


def decode_revert_bytes(revert_hex: str) -> Dict[str, Any]:
    """Decodes raw revert bytes into error name, selector, and human parameters."""
    clean_hex = (revert_hex or "").strip().lower()
    if clean_hex.startswith("0x"):
        clean_hex = clean_hex[2:]

    if not clean_hex:
        return {
            "error_type": "EMPTY_REVERT",
            "selector": None,
            "message": "Call reverted with empty revert data (0x)",
            "raw_hex": "0x",
        }

    raw_bytes = bytes.fromhex(clean_hex)
    if len(raw_bytes) < 4:
        return {
            "error_type": "TRUNCATED_ERROR",
            "selector": "0x" + clean_hex,
            "message": f"Raw bytes shorter than 4-byte selector: {len(raw_bytes)} bytes",
            "raw_hex": "0x" + clean_hex,
        }

    selector = "0x" + clean_hex[:8]
    payload = raw_bytes[4:]
    error_name = KNOWN_ERROR_SELECTORS.get(selector, f"UNKNOWN_SELECTOR_{selector}")

    # Standard Error(string) decoding
    if selector == calc_selector("Error(string)"):
        try:
            if len(payload) >= 64:
                str_offset = int.from_bytes(payload[0:32], "big")
                str_len = int.from_bytes(payload[str_offset : str_offset + 32], "big")
                str_bytes = payload[str_offset + 32 : str_offset + 32 + str_len]
                msg = str_bytes.decode("utf-8", errors="replace")
                return {
                    "error_type": "Error(string)",
                    "selector": selector,
                    "message": msg,
                    "raw_hex": "0x" + clean_hex,
                }
        except Exception as ex:
            return {
                "error_type": "Error(string)_PARSE_FAIL",
                "selector": selector,
                "message": f"Failed parsing string: {ex}",
                "raw_hex": "0x" + clean_hex,
            }

    # Panic(uint256) decoding
    if selector == calc_selector("Panic(uint256)"):
        panic_code = int.from_bytes(payload[:32], "big") if len(payload) >= 32 else None
        return {
            "error_type": "Panic(uint256)",
            "selector": selector,
            "panic_code": panic_code,
            "message": f"Solidity Panic code: {hex(panic_code) if panic_code is not None else 'unknown'}",
            "raw_hex": "0x" + clean_hex,
        }

    # V4QuoteDelta(int128,int128)
    if selector == calc_selector("V4QuoteDelta(int128,int128)"):
        d0 = int.from_bytes(payload[0:32], "big", signed=True) if len(payload) >= 32 else None
        d1 = int.from_bytes(payload[32:64], "big", signed=True) if len(payload) >= 64 else None
        return {
            "error_type": "V4QuoteDelta",
            "selector": selector,
            "delta0": d0,
            "delta1": d1,
            "message": f"Expected V4 quoting delta: delta0={d0}, delta1={d1}",
            "raw_hex": "0x" + clean_hex,
        }

    return {
        "error_type": error_name,
        "selector": selector,
        "message": f"Reverted with selector {selector} ({error_name})",
        "raw_hex": "0x" + clean_hex,
    }


def encode_v4_pool_key(meta: Dict[str, Any]) -> bytes:
    """Encodes PoolKey struct as 160 bytes: abi.encode(Currency, Currency, uint24, int24, IHooks)."""
    c0_str = meta.get("token0") or meta.get("currency0") or ZERO_ADDR
    c1_str = meta.get("token1") or meta.get("currency1") or ZERO_ADDR
    c0 = bytes.fromhex(c0_str.lower().replace("0x", "").zfill(64))
    c1 = bytes.fromhex(c1_str.lower().replace("0x", "").zfill(64))
    fee = int(meta.get("fee", 0)).to_bytes(32, "big", signed=False)
    ts = int(meta.get("tickSpacing") if meta.get("tickSpacing") is not None else meta.get("tick_spacing", 60))
    tick = ts.to_bytes(32, "big", signed=True)
    hooks_str = meta.get("hooks") or ZERO_ADDR
    hooks = bytes.fromhex(hooks_str.lower().replace("0x", "").zfill(64))
    return c0 + c1 + fee + tick + hooks


def encode_quote_leg(
    pool_key_bytes: bytes,
    token_in: str,
    amount_in: int,
    pool_addr: str = ZERO_ADDR,
) -> str:
    """
    Encodes quoteLeg(address,bytes,address,uint256).
    Selector is calculated dynamically at runtime.
    """
    sel = calc_selector("quoteLeg(address,bytes,address,uint256)")
    pool_word = pool_addr.lower().replace("0x", "").zfill(64)
    off_bytes = hex(128)[2:].zfill(64)
    tin_word = token_in.lower().replace("0x", "").zfill(64)
    ain_word = hex(amount_in)[2:].zfill(64)
    len_key = hex(len(pool_key_bytes))[2:].zfill(64)
    pad_len = ((len(pool_key_bytes) + 31) // 32) * 32
    key_hex = pool_key_bytes.hex().ljust(pad_len * 2, "0")
    return sel + pool_word + off_bytes + tin_word + ain_word + len_key + key_hex


def encode_quote_roundtrip(
    pool_a: str,
    key_bytes_a: bytes,
    pool_b: str,
    key_bytes_b: bytes,
    tok_quote: str,
    tok_base: str,
    amounts_in: List[int],
    is_old: bool = False,
) -> str:
    """
    Encodes quoteRoundtripUniversal(address,bytes,address,bytes,address,address,uint256[]).
    - If is_old is True: passes raw pool_a/pool_b (which may be 32-byte PoolId) directly in 32-byte address slot.
    - If is_old is False: passes 20-byte dummy zero address for V4 legs so ABI decoder upper bits check passes.
    """
    selector = calc_selector("quoteRoundtripUniversal(address,bytes,address,bytes,address,address,uint256[])")
    if is_old:
        pa = pool_a.lower().replace("0x", "").zfill(64)
        pb = pool_b.lower().replace("0x", "").zfill(64)
    else:
        addr_a = "0000000000000000000000000000000000000000" if (len(key_bytes_a) >= 160 or len(pool_a.replace("0x", "")) > 40) else pool_a.lower().replace("0x", "")[-40:]
        addr_b = "0000000000000000000000000000000000000000" if (len(key_bytes_b) >= 160 or len(pool_b.replace("0x", "")) > 40) else pool_b.lower().replace("0x", "")[-40:]
        pa = addr_a.zfill(64)
        pb = addr_b.zfill(64)

    tq = tok_quote.lower().replace("0x", "").zfill(64)
    tb = tok_base.lower().replace("0x", "").zfill(64)

    # Head: 7 words (224 bytes)
    off_keyA = 224
    pad_len_A = ((len(key_bytes_a) + 31) // 32) * 32
    size_payload_A = 32 + pad_len_A

    off_keyB = off_keyA + size_payload_A
    pad_len_B = ((len(key_bytes_b) + 31) // 32) * 32
    size_payload_B = 32 + pad_len_B

    off_amts = off_keyB + size_payload_B

    head = (
        pa
        + hex(off_keyA)[2:].zfill(64)
        + pb
        + hex(off_keyB)[2:].zfill(64)
        + tq
        + tb
        + hex(off_amts)[2:].zfill(64)
    )

    data_keyA = hex(len(key_bytes_a))[2:].zfill(64) + (
        key_bytes_a.hex().ljust(pad_len_A * 2, "0") if len(key_bytes_a) > 0 else ""
    )
    data_keyB = hex(len(key_bytes_b))[2:].zfill(64) + (
        key_bytes_b.hex().ljust(pad_len_B * 2, "0") if len(key_bytes_b) > 0 else ""
    )
    data_amts = hex(len(amounts_in))[2:].zfill(64) + "".join(
        hex(a)[2:].zfill(64) for a in amounts_in
    )

    return selector + head + data_keyA + data_keyB + data_amts


def decode_roundtrip_result(result_hex: str) -> Optional[Tuple[int, int, int, int, int]]:
    """
    Decodes: (uint256 sizeUsdg, uint8 direction, uint256 leg1Out, uint256 leg2Out, int256 grossProfitUsdg)
    """
    if not result_hex or len(result_hex) < 322:
        return None
    raw_b = bytes.fromhex(result_hex[2:])
    size_usdg = int.from_bytes(raw_b[0:32], "big")
    direction = int.from_bytes(raw_b[32:64], "big")
    leg1_out = int.from_bytes(raw_b[64:96], "big")
    leg2_out = int.from_bytes(raw_b[96:128], "big")
    gross_profit_raw = int.from_bytes(raw_b[128:160], "big", signed=True)
    return (size_usdg, direction, leg1_out, leg2_out, gross_profit_raw)


def resolve_registry_path(reg_path_str: Optional[str] = None) -> Path:
    if reg_path_str:
        p = Path(reg_path_str)
        if p.exists():
            return p
    env_p = os.environ.get("POOL_REGISTRY_PATH")
    if env_p and Path(env_p).exists():
        return Path(env_p)
    default_p = ROOT / "data" / "pool_registry.json"
    if default_p.exists():
        return default_p
    parent_p = ROOT.parent / "pool_registry.json"
    if parent_p.exists():
        return parent_p
    return default_p


def load_pool_registry(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict) and "pools" in data:
        raw_pools = data["pools"]
    elif isinstance(data, dict):
        raw_pools = data
    else:
        raw_pools = {}
    return {str(k).lower().strip(): v for k, v in raw_pools.items()}


def identify_v4_pool(ep: Dict[str, Any], registry: Dict[str, Any]) -> Tuple[Optional[str], Optional[Dict[str, Any]], bool]:
    """
    Identifies which side of the episode is Uniswap V4:
    Returns (v4_pool_id, v4_meta, is_a_side).
    """
    pa = str(ep.get("pool_a", "")).lower().strip()
    pb = str(ep.get("pool_b", "")).lower().strip()

    meta_a = registry.get(pa)
    meta_b = registry.get(pb)

    is_v4_a = bool(meta_a and meta_a.get("is_v4"))
    is_v4_b = bool(meta_b and meta_b.get("is_v4"))

    if not is_v4_a and not is_v4_b:
        if ep.get("venue_a") == "uniswap_v4" or len(pa.replace("0x", "")) == 64:
            is_v4_a = True
        elif ep.get("venue_b") == "uniswap_v4" or len(pb.replace("0x", "")) == 64:
            is_v4_b = True

    if is_v4_a:
        return pa, meta_a, True
    elif is_v4_b:
        return pb, meta_b, False
    return None, None, False


def resolve_token_decimals(
    token_addr: str,
    v4_meta: Optional[Dict[str, Any]] = None,
    ep: Optional[Dict[str, Any]] = None,
    registry: Optional[Dict[str, Any]] = None,
) -> Optional[int]:
    """Resolves token decimals from registry, episode metadata, or known tokens."""
    t_norm = token_addr.lower().strip()
    if t_norm in KNOWN_TOKEN_DECIMALS:
        return KNOWN_TOKEN_DECIMALS[t_norm]

    # Check v4_meta
    if v4_meta:
        if "token0_decimals" in v4_meta and v4_meta["token0_decimals"] is not None:
            return int(v4_meta["token0_decimals"])
        if "decimals0" in v4_meta and v4_meta["decimals0"] is not None:
            return int(v4_meta["decimals0"])
        if "decimals" in v4_meta and v4_meta["decimals"] is not None:
            return int(v4_meta["decimals"])

    # Check episode
    if ep:
        if "token0_decimals" in ep and ep["token0_decimals"] is not None:
            return int(ep["token0_decimals"])
        if "decimals0" in ep and ep["decimals0"] is not None:
            return int(ep["decimals0"])
        if "token_decimals" in ep and isinstance(ep["token_decimals"], dict):
            if t_norm in ep["token_decimals"]:
                return int(ep["token_decimals"][t_norm])

    # Check registry entry for token
    if registry and t_norm in registry:
        cand = registry[t_norm]
        if isinstance(cand, dict) and "decimals" in cand and cand["decimals"] is not None:
            return int(cand["decimals"])

    return None


def get_quoter_bytecode(quoter_sol_path: Optional[Path] = None) -> str:
    """Compiles and returns runtime bytecode for UniversalOpportunityQuoter."""
    target_path = quoter_sol_path or (ROOT / "contracts" / "UniversalOpportunityQuoter.sol")
    import subprocess
    solc_bin = resolve_solc()
    out = subprocess.check_output(
        [solc_bin, "--optimize", "--bin-runtime", str(target_path)]
    ).decode("utf-8")
    bin_hex = "0x" + out.split("UniversalOpportunityQuoter =======\nBinary of the runtime part:\n")[1].split("\n")[0].strip()
    return bin_hex


def extract_revert_raw(res: Dict[str, Any]) -> str:
    err = res.get("error")
    revert_data = ""
    if isinstance(err, dict):
        revert_data = err.get("data") or err.get("message") or ""
    elif isinstance(err, str):
        revert_data = err
    if not revert_data and res.get("result") and isinstance(res.get("result"), str) and res["result"] != "0x":
        revert_data = res["result"]
    return revert_data or "0x"


def probe_episode(
    client: Any,
    ep: Dict[str, Any],
    registry: Dict[str, Any],
    bytecode: str,
    calls_executed_ref: List[int],
    max_calls: int,
    call_counts_ref: Dict[str, int],
) -> Optional[Dict[str, Any]]:
    """
    Executes diagnostic state-override probe on a single qualified V4 episode:
    1. Tests direct isolated quoteLeg on V4 pool with small amount based on decimals.
    2. Tests roundtrip call with old encoding (32-byte PoolId in address slot) vs fixed encoding.
    Enforces total call budget per eth_call.
    """
    v4_pool_id, v4_meta, is_a_side = identify_v4_pool(ep, registry)
    if not v4_meta or v4_meta.get("status") != "RESOLVED":
        return None

    # Verify all required V4 PoolKey fields are present
    required_keys = ("token0", "token1", "fee", "tickSpacing", "hooks")
    if not all(k in v4_meta for k in required_keys):
        return None

    t0_raw = str(v4_meta.get("token0", ZERO_ADDR)).lower()
    token_in = WETH_ADDR if t0_raw == ZERO_ADDR else t0_raw
    dec = resolve_token_decimals(token_in, v4_meta, ep, registry)
    if dec is None:
        return None

    amount_in = (10 ** dec) // 100
    b_num = ep.get("open_block", 0)
    block_ref = hex(b_num) if b_num > 0 else "latest"
    state_override = {STATE_OVERRIDE_ADDR: {"code": bytecode}}

    key_bytes = encode_v4_pool_key(v4_meta)

    # 1. Direct Leg Call
    direct_leg_res: Optional[Dict[str, Any]] = None
    if calls_executed_ref[0] < max_calls:
        calldata_leg = encode_quote_leg(key_bytes, token_in, amount_in)
        tx_leg = {"to": STATE_OVERRIDE_ADDR, "data": calldata_leg}
        res_leg = client.call_raw("eth_call", [tx_leg, block_ref, state_override])
        calls_executed_ref[0] += 1
        if res_leg.get("ok"):
            call_counts_ref["direct_leg_ok_count"] += 1
            amt_out = None
            if res_leg.get("result") and len(res_leg["result"]) >= 66:
                amt_out = int(res_leg["result"][2:66], 16)
            direct_leg_res = {
                "status": "OK",
                "amount_out": amt_out,
                "raw_revert_hex": None,
                "decoded_error": None,
            }
        else:
            call_counts_ref["direct_leg_revert_count"] += 1
            rev_raw = extract_revert_raw(res_leg)
            direct_leg_res = {
                "status": "REVERT",
                "amount_out": None,
                "raw_revert_hex": rev_raw,
                "decoded_error": decode_revert_bytes(rev_raw),
            }

    # Prepare roundtrip arguments
    pool_a = str(ep.get("pool_a", "")).lower()
    pool_b = str(ep.get("pool_b", "")).lower()
    key_bytes_a = key_bytes if is_a_side else b""
    key_bytes_b = b"" if is_a_side else key_bytes

    tokens = [str(t).lower().strip() for t in ep.get("tokens", [])]
    norm_tokens = [normalize_token_addr(t) for t in tokens]
    if USDG_ADDR in norm_tokens:
        tok_quote = USDG_ADDR
        tok_base = norm_tokens[1] if tok_quote == norm_tokens[0] else norm_tokens[0]
        quote_dec = 6
    elif USDC_ADDR in norm_tokens:
        tok_quote = USDC_ADDR
        tok_base = norm_tokens[1] if tok_quote == norm_tokens[0] else norm_tokens[0]
        quote_dec = 6
    elif WETH_ADDR in norm_tokens:
        tok_quote = WETH_ADDR
        tok_base = norm_tokens[1] if tok_quote == norm_tokens[0] else norm_tokens[0]
        quote_dec = 18
    elif len(norm_tokens) >= 2:
        tok_quote = norm_tokens[0]
        tok_base = norm_tokens[1]
        quote_dec = resolve_token_decimals(tok_quote, None, ep, registry) or 18
    else:
        tok_quote = token_in
        tok_base = WETH_ADDR if token_in != WETH_ADDR else USDG_ADDR
        quote_dec = dec

    small_quote_in = (10 ** quote_dec) // 100
    amounts_in = [small_quote_in]

    # 2. Roundtrip Old Encoding Call
    roundtrip_old_res: Optional[Dict[str, Any]] = None
    if calls_executed_ref[0] < max_calls:
        cd_old = encode_quote_roundtrip(
            pool_a, key_bytes_a, pool_b, key_bytes_b, tok_quote, tok_base, amounts_in, is_old=True
        )
        tx_old = {"to": STATE_OVERRIDE_ADDR, "data": cd_old}
        res_old = client.call_raw("eth_call", [tx_old, block_ref, state_override])
        calls_executed_ref[0] += 1
        if res_old.get("ok"):
            call_counts_ref["roundtrip_old_ok_count"] += 1
            dec_rt = decode_roundtrip_result(res_old.get("result", ""))
            roundtrip_old_res = {
                "status": "OK",
                "gross_profit": dec_rt[4] if dec_rt is not None else None,
                "raw_revert_hex": None,
                "decoded_error": None,
            }
        else:
            call_counts_ref["roundtrip_old_revert_count"] += 1
            rev_raw = extract_revert_raw(res_old)
            roundtrip_old_res = {
                "status": "REVERT",
                "gross_profit": None,
                "raw_revert_hex": rev_raw,
                "decoded_error": decode_revert_bytes(rev_raw),
            }

    # 3. Roundtrip Fixed Encoding Call
    roundtrip_fixed_res: Optional[Dict[str, Any]] = None
    if calls_executed_ref[0] < max_calls:
        cd_fixed = encode_quote_roundtrip(
            pool_a, key_bytes_a, pool_b, key_bytes_b, tok_quote, tok_base, amounts_in, is_old=False
        )
        tx_fixed = {"to": STATE_OVERRIDE_ADDR, "data": cd_fixed}
        res_fixed = client.call_raw("eth_call", [tx_fixed, block_ref, state_override])
        calls_executed_ref[0] += 1
        if res_fixed.get("ok"):
            call_counts_ref["roundtrip_fixed_ok_count"] += 1
            dec_rt = decode_roundtrip_result(res_fixed.get("result", ""))
            roundtrip_fixed_res = {
                "status": "OK",
                "gross_profit": dec_rt[4] if dec_rt is not None else None,
                "raw_revert_hex": None,
                "decoded_error": None,
            }
        else:
            call_counts_ref["roundtrip_fixed_revert_count"] += 1
            rev_raw = extract_revert_raw(res_fixed)
            roundtrip_fixed_res = {
                "status": "REVERT",
                "gross_profit": None,
                "raw_revert_hex": rev_raw,
                "decoded_error": decode_revert_bytes(rev_raw),
            }

    return {
        "episode_id": ep.get("episode_id"),
        "open_block": b_num,
        "v4_pool_id": v4_pool_id,
        "v4_side": "pool_a" if is_a_side else "pool_b",
        "v4_hooks": v4_meta.get("hooks", ZERO_ADDR),
        "v4_fee": v4_meta.get("fee", 0),
        "v4_token0": v4_meta.get("token0", ZERO_ADDR),
        "v4_token1": v4_meta.get("token1", ZERO_ADDR),
        "token_in": token_in,
        "amount_in": amount_in,
        "direct_leg": direct_leg_res,
        "roundtrip_old": roundtrip_old_res,
        "roundtrip_fixed": roundtrip_fixed_res,
    }


def run_probe(
    episodes_path: Path | str,
    registry_path: Optional[Path | str] = None,
    max_calls: int = 20,
    out_path: Optional[Path | str] = None,
    client: Optional[Any] = None,
    bytecode: Optional[str] = None,
) -> Dict[str, Any]:
    """Runs the V4 Revert Diagnostic Probe with strict call caps and returns the output dict."""
    enforced_max_calls = min(max(1, max_calls), 50)
    print(f"[*] Starting V4 Revert Diagnostic Probe (Enforced Call Hard Cap: {enforced_max_calls})...")

    ep_p = Path(episodes_path)
    if not ep_p.exists():
        raise FileNotFoundError(f"Episodes file not found: {ep_p}")

    with open(ep_p, "r", encoding="utf-8") as f:
        ep_data = json.load(f)

    if isinstance(ep_data, dict) and "sampled_episodes" in ep_data:
        episodes_list = ep_data["sampled_episodes"]
    elif isinstance(ep_data, list):
        episodes_list = ep_data
    else:
        episodes_list = []

    resolved_reg_p = resolve_registry_path(str(registry_path) if registry_path else None)
    registry = load_pool_registry(resolved_reg_p)
    print(f"[*] Loaded {len(registry)} pools from registry at {resolved_reg_p}.")

    audit_client = client if client is not None else AlchemyAuditClient()
    runtime_bytecode = bytecode if bytecode is not None else get_quoter_bytecode()

    total_evaluated = len(episodes_list)
    episodes_probed = 0
    episodes_skipped = 0
    skip_reasons = {
        "SKIPPED_NOT_V4": 0,
        "SKIPPED_NO_REGISTRY_META": 0,
        "SKIPPED_NO_DECIMALS": 0,
    }
    call_counts = {
        "direct_leg_ok_count": 0,
        "direct_leg_revert_count": 0,
        "roundtrip_old_ok_count": 0,
        "roundtrip_old_revert_count": 0,
        "roundtrip_fixed_ok_count": 0,
        "roundtrip_fixed_revert_count": 0,
    }

    results: List[Dict[str, Any]] = []
    skipped_list: List[Dict[str, Any]] = []
    calls_executed_ref = [0]

    for ep in episodes_list:
        if calls_executed_ref[0] >= enforced_max_calls:
            break

        # Check V4 candidacy
        is_v4_ep = ep.get("is_v4") or ep.get("venue_a") == "uniswap_v4" or ep.get("venue_b") == "uniswap_v4"
        if not is_v4_ep:
            episodes_skipped += 1
            skip_reasons["SKIPPED_NOT_V4"] += 1
            skipped_list.append({"episode_id": ep.get("episode_id"), "reason": "SKIPPED_NOT_V4"})
            continue

        # Check registry metadata
        v4_pool_id, v4_meta, is_a_side = identify_v4_pool(ep, registry)
        if not v4_meta or v4_meta.get("status") != "RESOLVED":
            episodes_skipped += 1
            skip_reasons["SKIPPED_NO_REGISTRY_META"] += 1
            skipped_list.append({
                "episode_id": ep.get("episode_id"),
                "v4_pool_id": v4_pool_id,
                "reason": "SKIPPED_NO_REGISTRY_META",
            })
            continue

        required_keys = ("token0", "token1", "fee", "tickSpacing", "hooks")
        if not all(k in v4_meta for k in required_keys):
            episodes_skipped += 1
            skip_reasons["SKIPPED_NO_REGISTRY_META"] += 1
            skipped_list.append({
                "episode_id": ep.get("episode_id"),
                "v4_pool_id": v4_pool_id,
                "reason": "SKIPPED_NO_REGISTRY_META",
            })
            continue

        # Check token decimals
        t0_raw = str(v4_meta.get("token0", ZERO_ADDR)).lower()
        token_in = WETH_ADDR if t0_raw == ZERO_ADDR else t0_raw
        dec = resolve_token_decimals(token_in, v4_meta, ep, registry)
        if dec is None:
            episodes_skipped += 1
            skip_reasons["SKIPPED_NO_DECIMALS"] += 1
            skipped_list.append({
                "episode_id": ep.get("episode_id"),
                "v4_pool_id": v4_pool_id,
                "token_in": token_in,
                "reason": "SKIPPED_NO_DECIMALS",
            })
            continue

        rec = probe_episode(
            client=audit_client,
            ep=ep,
            registry=registry,
            bytecode=runtime_bytecode,
            calls_executed_ref=calls_executed_ref,
            max_calls=enforced_max_calls,
            call_counts_ref=call_counts,
        )
        if rec is not None:
            results.append(rec)
            episodes_probed += 1

    # Dynamic verdict assembled solely from numerical counts (no pre-baked conclusion words)
    conclusion_data = {
        "roundtrip_old_revert_count": call_counts["roundtrip_old_revert_count"],
        "roundtrip_old_ok_count": call_counts["roundtrip_old_ok_count"],
        "roundtrip_fixed_ok_count": call_counts["roundtrip_fixed_ok_count"],
        "roundtrip_fixed_revert_count": call_counts["roundtrip_fixed_revert_count"],
        "direct_leg_ok_count": call_counts["direct_leg_ok_count"],
        "direct_leg_revert_count": call_counts["direct_leg_revert_count"],
        "metric_fixed_ok_ratio": (
            round(call_counts["roundtrip_fixed_ok_count"] / call_counts["roundtrip_old_revert_count"], 4)
            if call_counts["roundtrip_old_revert_count"] > 0
            else "DEGENERATE_DENOMINATOR_ZERO"
        ),
        "counts_assembly": (
            f"evaluated_{total_evaluated}_probed_{episodes_probed}_skipped_{episodes_skipped}_"
            f"old_revert_{call_counts['roundtrip_old_revert_count']}_fixed_ok_{call_counts['roundtrip_fixed_ok_count']}"
        ),
    }

    out_doc = {
        "schema_version": "ats-v4-revert-probe/2.0",
        "requested_max_calls": max_calls,
        "enforced_max_calls": enforced_max_calls,
        "calls_executed": calls_executed_ref[0],
        "summary": {
            "total_episodes_evaluated": total_evaluated,
            "episodes_probed": episodes_probed,
            "episodes_skipped": episodes_skipped,
            "skip_reasons": skip_reasons,
            "direct_leg_ok_count": call_counts["direct_leg_ok_count"],
            "direct_leg_revert_count": call_counts["direct_leg_revert_count"],
            "roundtrip_old_ok_count": call_counts["roundtrip_old_ok_count"],
            "roundtrip_old_revert_count": call_counts["roundtrip_old_revert_count"],
            "roundtrip_fixed_ok_count": call_counts["roundtrip_fixed_ok_count"],
            "roundtrip_fixed_revert_count": call_counts["roundtrip_fixed_revert_count"],
            "conclusion": conclusion_data,
        },
        "results": results,
        "skipped": skipped_list,
    }

    if out_path:
        out_p = Path(out_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with open(out_p, "w", encoding="utf-8") as f:
            json.dump(out_doc, f, indent=2)
        print(f"[✓] Probe results saved to {out_p}.")

    return out_doc


def main():
    parser = argparse.ArgumentParser(description="Uniswap V4 Quoter Revert Diagnostic Probe")
    parser.add_argument("--episodes", required=True, help="Input episodes JSON file")
    parser.add_argument("--registry", default=str(ROOT / "data" / "pool_registry.json"), help="Pool registry JSON")
    parser.add_argument("--max-calls", type=int, default=20, help="Maximum eth_call operations (capped at 50)")
    parser.add_argument("--out", required=True, help="Output diagnostic results JSON path")
    args = parser.parse_args()

    run_probe(
        episodes_path=args.episodes,
        registry_path=args.registry,
        max_calls=args.max_calls,
        out_path=args.out,
    )


if __name__ == "__main__":
    main()
