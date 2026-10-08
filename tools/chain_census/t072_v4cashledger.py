"""
T072: Independent Census of Signed Uniswap V4 Cash Asset Ledger Exposure in Spray Window.
Strictly offline, foreground-only, no RPC/network.
"""

from typing import Dict, Any, List, Tuple, Optional, Set
from pathlib import Path
import json
import collections
import hashlib
from Crypto.Hash import keccak

# Allowlisted constants from repo config
V4_POOL_MANAGER: str = "0x8366a39cc670b4001a1121b8f6a443a643e40951".lower()
V4_SWAP_TOPIC: str = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f".lower()
ERC20_TRANSFER_TOPIC: str = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef".lower()
ZERO_ADDRESS: str = "0x0000000000000000000000000000000000000000"
WETH_ADDRESS: str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()

# Bounds
MIN_INT128: int = - (1 << 127)
MAX_INT128: int = (1 << 127) - 1
TWO_POW_128: int = 1 << 128
TWO_POW_256: int = 1 << 256
HEX_CHARS: Set[str] = set("0123456789abcdefABCDEF")


def is_valid_hex(s: Any) -> bool:
    """Checks whether s is a string strictly composed of hex characters."""
    if not isinstance(s, str) or isinstance(s, bool):
        return False
    clean = s[2:] if s.startswith("0x") or s.startswith("0X") else s
    if not clean:
        return False
    return all(c in HEX_CHARS for c in clean)


def is_valid_address(s: Any) -> bool:
    """Checks whether s is a standard 20-byte hex address (0x + 40 hex chars)."""
    if not isinstance(s, str) or isinstance(s, bool):
        return False
    if not (s.startswith("0x") or s.startswith("0X")):
        return False
    if len(s) != 42:
        return False
    return all(c in HEX_CHARS for c in s[2:])


def decode_signed_int128_strict(word_hex: Any) -> Tuple[bool, int, str]:
    """
    Decodes a 32-byte hex word as a signed int128 under strict EVM sign-extension rules.
    If value >= 0, high 16 bytes (32 hex characters) must be strictly all '0'.
    If value < 0, high 16 bytes (32 hex characters) must be strictly all 'f'/'F'.
    Returns (is_valid, value, reason).
    """
    if not isinstance(word_hex, str) or isinstance(word_hex, bool):
        return False, 0, "UNKNOWN_MALFORMED_TYPE"
    
    clean_hex = word_hex.replace("0x", "").strip()
    if len(clean_hex) != 64:
        return False, 0, f"INVALID_WORD_LENGTH_{len(clean_hex)}"
    if not all(c in HEX_CHARS for c in clean_hex):
        return False, 0, "NON_HEX_CHARACTERS"

    high_16_bytes = clean_hex[:32]
    val_u256 = int(clean_hex, 16)
    
    if val_u256 >= (1 << 255):
        val_s256 = val_u256 - TWO_POW_256
        if high_16_bytes.lower() != "f" * 32:
            return False, val_s256, "SIGN_EXTENSION_INVALID_NEGATIVE"
    else:
        val_s256 = val_u256
        if high_16_bytes != "0" * 32:
            return False, val_s256, "SIGN_EXTENSION_INVALID_POSITIVE"

    if val_s256 < MIN_INT128 or val_s256 > MAX_INT128:
        return False, val_s256, f"OUT_OF_INT128_BOUNDS_{val_s256}"

    return True, val_s256, "OK"


def compute_pool_id(
    currency0: str,
    currency1: str,
    fee: int,
    tick_spacing: int,
    hooks: str,
) -> str:
    """
    Computes Uniswap V4 PoolId = keccak256(abi.encode(PoolKey)).
    PoolKey = (address currency0, address currency1, uint24 fee, int24 tickSpacing, address hooks)
    """
    w0 = int(currency0, 16).to_bytes(32, "big")
    w1 = int(currency1, 16).to_bytes(32, "big")
    w2 = int(fee).to_bytes(32, "big")
    w3 = int(tick_spacing).to_bytes(32, "big", signed=(tick_spacing < 0))
    w4 = int(hooks, 16).to_bytes(32, "big")
    encoded = w0 + w1 + w2 + w3 + w4

    k = keccak.new(digest_bits=256)
    k.update(encoded)
    return "0x" + k.hexdigest().lower()


def parse_v4_swap_log(
    log: Any,
    configured_pool_manager: str = V4_POOL_MANAGER,
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """
    Parses Uniswap V4 PoolManager Swap log with strict validation:
    - Address must equal configured PoolManager (type safe, no bool coercion).
    - Exactly 3 topics: [V4_SWAP_TOPIC, poolId, sender].
    - Sender topic must have exact 12-byte zero padding (24 hex zeros).
    - Exact 6 32-byte words (192 bytes = 384 hex chars). Rejects extra ABI words.
    - Strict high-word zero width checks on uint160, uint128, uint24.
    - Strict sign-extension checks on int128 and int24.
    """
    if not isinstance(log, dict):
        return False, None, "UNKNOWN_MALFORMED_TYPE"

    raw_addr = log.get("address")
    if not isinstance(raw_addr, str) or isinstance(raw_addr, bool):
        return False, None, "UNKNOWN_MALFORMED_TYPE"
    if not is_valid_address(raw_addr):
        return False, None, f"INVALID_EMITTER_ADDRESS_{raw_addr}"
    
    emitter = raw_addr.lower()
    if emitter != configured_pool_manager.lower():
        return False, None, f"EMITTER_MISMATCH_{emitter}"

    topics = log.get("topics")
    if not isinstance(topics, list):
        return False, None, "UNKNOWN_MALFORMED_TYPE"
    if len(topics) != 3:
        return False, None, f"TOPIC_COUNT_MISMATCH_{len(topics)}"

    for idx, t in enumerate(topics):
        if not isinstance(t, str) or isinstance(t, bool):
            return False, None, "UNKNOWN_MALFORMED_TYPE"
        if not (t.startswith("0x") and len(t) == 66 and is_valid_hex(t[2:])):
            return False, None, f"INVALID_TOPIC_HEX_AT_{idx}"

    t0 = topics[0].lower()
    if t0 != V4_SWAP_TOPIC:
        return False, None, f"TOPIC0_MISMATCH_{t0}"

    pool_id_raw = topics[1].lower()
    sender_raw = topics[2]

    # Address padding validation: high 12 bytes (24 hex characters) must be all '0'
    sender_padding = sender_raw[2:26]
    if sender_padding != "0" * 24:
        return False, None, f"SENDER_ADDRESS_PADDING_NOT_ZERO_{sender_padding}"
    sender = "0x" + sender_raw[26:].lower()

    raw_data = log.get("data")
    if not isinstance(raw_data, str) or isinstance(raw_data, bool):
        return False, None, "UNKNOWN_MALFORMED_TYPE"
    
    data_hex = raw_data[2:] if raw_data.startswith("0x") else raw_data

    # Strict: exact 6 words (384 hex characters). Reject extra ABI words!
    if len(data_hex) != 384:
        return False, None, f"DATA_WIDTH_NOT_EXACT_6_WORDS_{len(data_hex)}"
    if not is_valid_hex(data_hex):
        return False, None, "DATA_NOT_VALID_HEX"

    # Word 0: amount0 (int128)
    ok0, amt0, err0 = decode_signed_int128_strict(data_hex[0:64])
    if not ok0:
        return False, None, f"AMOUNT0_{err0}"

    # Word 1: amount1 (int128)
    ok1, amt1, err1 = decode_signed_int128_strict(data_hex[64:128])
    if not ok1:
        return False, None, f"AMOUNT1_{err1}"

    # Word 2: sqrtPriceX96 (uint160) - high 96 bits (24 hex chars) must be zero
    w2 = data_hex[128:192]
    if w2[:24] != "0" * 24:
        return False, None, "SQRT_PRICE_HIGH_WORD_NOT_ZERO"
    sqrt_price = int(w2, 16)
    if sqrt_price >= (1 << 160):
        return False, None, f"SQRT_PRICE_OVERFLOW_{sqrt_price}"

    # Word 3: liquidity (uint128) - high 128 bits (32 hex chars) must be zero
    w3 = data_hex[192:256]
    if w3[:32] != "0" * 32:
        return False, None, "LIQUIDITY_HIGH_WORD_NOT_ZERO"
    liquidity = int(w3, 16)
    if liquidity >= TWO_POW_128:
        return False, None, f"LIQUIDITY_OVERFLOW_{liquidity}"

    # Word 4: tick (int24) - high 232 bits (58 hex chars) must be sign-extended
    w4 = data_hex[256:320]
    w4_high = w4[:58]
    val4 = int(w4, 16)
    if val4 >= (1 << 255):
        s4 = val4 - TWO_POW_256
        if w4_high.lower() != "f" * 58:
            return False, None, "TICK_SIGN_EXTENSION_INVALID_NEGATIVE"
    else:
        s4 = val4
        if w4_high != "0" * 58:
            return False, None, "TICK_SIGN_EXTENSION_INVALID_POSITIVE"
    if s4 < -(1 << 23) or s4 > ((1 << 23) - 1):
        return False, None, f"TICK_OVERFLOW_{s4}"

    # Word 5: fee (uint24) - high 232 bits (58 hex chars) must be zero
    w5 = data_hex[320:384]
    if w5[:58] != "0" * 58:
        return False, None, "FEE_HIGH_WORD_NOT_ZERO"
    fee = int(w5, 16)
    if fee >= (1 << 24):
        return False, None, f"FEE_OVERFLOW_{fee}"

    parsed = {
        "pool_id": pool_id_raw,
        "sender": sender,
        "amount0": amt0,
        "amount1": amt1,
        "sqrtPriceX96": sqrt_price,
        "liquidity": liquidity,
        "tick": s4,
        "fee": fee,
        "log_index": log.get("logIndex"),
    }
    return True, parsed, "OK"


def strict_parse_erc20_transfer(log: Any) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """
    Parses ERC20 Transfer log with strict fail-closed validation:
    - Address must be valid 20-byte hex contract.
    - Exactly 3 topics: [ERC20_TRANSFER_TOPIC, from, to].
    - from and to must have exact 12-byte zero padding (24 hex zeros).
    - data must be exactly 64 hex characters (32 bytes uint256), no truncation, strict hex.
    """
    if not isinstance(log, dict):
        return False, None, "UNKNOWN_MALFORMED_TYPE"

    raw_addr = log.get("address")
    if not isinstance(raw_addr, str) or isinstance(raw_addr, bool):
        return False, None, "UNKNOWN_MALFORMED_TYPE"
    if not is_valid_address(raw_addr):
        return False, None, f"INVALID_EMITTER_ADDRESS_{raw_addr}"

    topics = log.get("topics")
    if not isinstance(topics, list):
        return False, None, "UNKNOWN_MALFORMED_TYPE"
    if len(topics) != 3:
        return False, None, f"TOPIC_COUNT_MISMATCH_{len(topics)}"

    for idx, t in enumerate(topics):
        if not isinstance(t, str) or isinstance(t, bool):
            return False, None, "UNKNOWN_MALFORMED_TYPE"
        if not (t.startswith("0x") and len(t) == 66 and is_valid_hex(t[2:])):
            return False, None, f"INVALID_TOPIC_HEX_AT_{idx}"

    if topics[0].lower() != ERC20_TRANSFER_TOPIC:
        return False, None, "TOPIC0_NOT_TRANSFER"

    # Address padding check
    t1 = topics[1]
    t2 = topics[2]
    if t1[2:26] != "0" * 24:
        return False, None, "FROM_ADDRESS_PADDING_NOT_ZERO"
    if t2[2:26] != "0" * 24:
        return False, None, "TO_ADDRESS_PADDING_NOT_ZERO"

    from_addr = "0x" + t1[26:].lower()
    to_addr = "0x" + t2[26:].lower()

    raw_data = log.get("data")
    if not isinstance(raw_data, str) or isinstance(raw_data, bool):
        return False, None, "UNKNOWN_MALFORMED_TYPE"
    data_hex = raw_data[2:] if raw_data.startswith("0x") else raw_data

    # Exact 64 hex characters (32 bytes)
    if len(data_hex) != 64:
        return False, None, f"TRANSFER_DATA_NOT_64_HEX_{len(data_hex)}"
    if not is_valid_hex(data_hex):
        return False, None, "TRANSFER_DATA_NOT_VALID_HEX"

    val = int(data_hex, 16)
    return True, {
        "token": raw_addr.lower(),
        "from": from_addr,
        "to": to_addr,
        "value": val,
    }, "OK"


def extract_erc20_transfers_and_burns(
    logs: List[Dict[str, Any]],
    target_contract: str,
    tx_from: str,
) -> Dict[str, Any]:
    """
    Extracts ERC20 Transfer events, balances by token for target_contract and tx_from,
    and token mints / burns using strict validation.
    """
    target = target_contract.lower() if target_contract else ""
    sender = tx_from.lower() if tx_from else ""

    target_balance_deltas: Dict[str, int] = collections.defaultdict(int)
    from_balance_deltas: Dict[str, int] = collections.defaultdict(int)
    mints_by_token: Dict[str, int] = collections.defaultdict(int)
    burns_by_token: Dict[str, int] = collections.defaultdict(int)
    all_transfer_records: List[Dict[str, Any]] = []

    for log in logs:
        is_tf, parsed, _ = strict_parse_erc20_transfer(log)
        if not is_tf or not parsed:
            continue

        token_addr = parsed["token"]
        f_addr = parsed["from"]
        t_addr = parsed["to"]
        val = parsed["value"]

        all_transfer_records.append(parsed)

        # Mint / Burn
        if f_addr == ZERO_ADDRESS:
            mints_by_token[token_addr] += val
        if t_addr == ZERO_ADDRESS:
            burns_by_token[token_addr] += val

        # Target contract delta
        if target:
            if t_addr == target:
                target_balance_deltas[token_addr] += val
            if f_addr == target:
                target_balance_deltas[token_addr] -= val

        # tx_from delta
        if sender:
            if t_addr == sender:
                from_balance_deltas[token_addr] += val
            if f_addr == sender:
                from_balance_deltas[token_addr] -= val

    weth_burn_val = burns_by_token.get(WETH_ADDRESS, 0)
    nonzero_target_tokens = [tok for tok, amt in target_balance_deltas.items() if amt != 0]
    nonzero_from_tokens = [tok for tok, amt in from_balance_deltas.items() if amt != 0]

    return {
        "target_balance_deltas": dict(target_balance_deltas),
        "from_balance_deltas": dict(from_balance_deltas),
        "mints_by_token": dict(mints_by_token),
        "burns_by_token": dict(burns_by_token),
        "transfer_count": len(all_transfer_records),
        "weth_burn_raw": weth_burn_val,
        "weth_burn_note": "WETH_BURN_IS_NOT_NATIVE_PROFIT",
        "native_internal_balance": "UNKNOWN",
        "nonzero_target_tokens_count": len(nonzero_target_tokens),
        "nonzero_from_tokens_count": len(nonzero_from_tokens),
        "has_multiasset_inventory": (len(nonzero_target_tokens) > 1 or len(nonzero_from_tokens) > 1),
        "automatic_pnl_possible": False,
        "automatic_pnl_exclusion_reason": "MULTI_ASSET_UNPRICED_OR_MISSING_INTERNAL_NATIVE_BALANCE",
    }


def load_and_merge_pool_metadata(
    formal_inputs_path: Optional[Path] = None,
    focus_watchlist_path: Optional[Path] = None,
) -> Tuple[Dict[str, Any], int]:
    """
    Loads formal-inputs and focus watchlist pools metadata.
    Stricttyped merge: conflicts marked UNKNOWN_MERGE_CONFLICT.
    Never defaults missing hooks or tick_spacing.
    """
    formal_pools: Dict[str, Any] = {}
    if formal_inputs_path and formal_inputs_path.exists():
        for line in formal_inputs_path.open():
            if not line.strip():
                continue
            obj = json.loads(line)
            if obj.get("name") == "pools" or "pools" in obj.get("value", {}):
                formal_pools = obj["value"]["pools"]
                break

    focus_pools: Dict[str, Any] = {}
    if focus_watchlist_path and focus_watchlist_path.exists():
        d = json.loads(focus_watchlist_path.read_text())
        focus_pools = d.get("pools", {})

    merged: Dict[str, Any] = {}
    conflict_count = 0
    all_keys = set(formal_pools.keys()) | set(focus_pools.keys())

    for k in all_keys:
        pf = formal_pools.get(k)
        pc = focus_pools.get(k)
        if pf and pc:
            conflict = False
            for field in ["token0", "token1", "fee", "tick_spacing", "hooks"]:
                vf = pf.get(field)
                vc = pc.get(field)
                if vf is not None and vc is not None:
                    if str(vf).lower() != str(vc).lower():
                        conflict = True
                        break
            if conflict:
                conflict_count += 1
                merged[k] = {"status": "UNKNOWN_MERGE_CONFLICT"}
            else:
                m = dict(pf)
                for k2, v2 in pc.items():
                    if v2 is not None and k2 not in m:
                        m[k2] = v2
                merged[k] = m
        elif pf:
            merged[k] = pf
        else:
            merged[k] = pc

    return merged, conflict_count


def verify_pool_key_mapping(
    pool_id: str,
    meta_dict: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Verifies pool_id against provided pool_key metadata using keccak256(abi.encode(PoolKey)).
    Note: ONLY proves conditional key mapping, NOT historical on-chain deployment.
    Missing hooks or tick_spacing must NOT be defaulted to zero, returns METADATA_INCOMPLETE_UNKNOWN.
    """
    if not meta_dict:
        return {
            "status": "METADATA_MISSING_UNKNOWN",
            "computed_id": None,
            "currency0": "UNKNOWN",
            "currency1": "UNKNOWN",
            "proof_scope": "CONDITIONAL_KEY_MAPPING_ONLY",
        }

    if meta_dict.get("status") == "UNKNOWN_MERGE_CONFLICT":
        return {
            "status": "UNKNOWN_MERGE_CONFLICT",
            "computed_id": None,
            "currency0": "UNKNOWN",
            "currency1": "UNKNOWN",
            "proof_scope": "CONDITIONAL_KEY_MAPPING_ONLY",
        }

    c0 = meta_dict.get("token0")
    c1 = meta_dict.get("token1")
    fee = meta_dict.get("fee")
    tick_spacing = meta_dict.get("tick_spacing")
    hooks = meta_dict.get("hooks")

    # Strict: do NOT default missing hooks or tick_spacing to zero!
    if c0 is None or c1 is None or fee is None or tick_spacing is None or hooks is None:
        return {
            "status": "METADATA_INCOMPLETE_UNKNOWN",
            "computed_id": None,
            "currency0": str(c0) if c0 is not None else "UNKNOWN",
            "currency1": str(c1) if c1 is not None else "UNKNOWN",
            "proof_scope": "CONDITIONAL_KEY_MAPPING_ONLY",
        }

    try:
        computed = compute_pool_id(str(c0), str(c1), int(fee), int(tick_spacing), str(hooks))
        is_match = (computed.lower() == pool_id.lower())
    except Exception as e:
        return {
            "status": f"COMPUTATION_ERROR_{str(e)}",
            "computed_id": None,
            "currency0": str(c0),
            "currency1": str(c1),
            "proof_scope": "CONDITIONAL_KEY_MAPPING_ONLY",
        }

    return {
        "status": "CONDITIONAL_KEY_MATCH" if is_match else "POOLID_METADATA_MISMATCH",
        "computed_id": computed,
        "currency0": str(c0).lower(),
        "currency1": str(c1).lower(),
        "fee": int(fee),
        "tick_spacing": int(tick_spacing),
        "hooks": str(hooks).lower(),
        "proof_scope": "CONDITIONAL_KEY_MAPPING_ONLY",
    }


def audit_and_hash_source_files(source_files_meta: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Computes exact SHA-256 and byte counts for each actual input file.
    Does not trust upstream SHA blindly.
    """
    manifest: List[Dict[str, Any]] = []
    all_matched = True

    for sf in source_files_meta:
        sp = Path(sf.get("path", ""))
        declared_sha = sf.get("sha256", "")
        declared_bytes = sf.get("bytes", 0)

        if not sp.exists():
            manifest.append({
                "path": str(sp),
                "status": "MISSING",
                "declared_sha256": declared_sha,
                "actual_sha256": None,
                "sha_matched": False,
            })
            all_matched = False
            continue

        content = sp.read_bytes()
        actual_sha = hashlib.sha256(content).hexdigest()
        actual_bytes = len(content)
        lines = len(content.splitlines())
        matched = (actual_sha == declared_sha)
        if not matched:
            all_matched = False

        manifest.append({
            "path": str(sp),
            "filename": sp.name,
            "status": "PRESENT",
            "lines": lines,
            "actual_bytes": actual_bytes,
            "actual_sha256": actual_sha,
            "declared_sha256": declared_sha,
            "sha_matched": matched,
        })

    return {
        "files_count": len(manifest),
        "all_declared_sha_matched": all_matched,
        "files": manifest,
    }


def check_receipt_equality(r1: Dict[str, Any], r2: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """
    Compares ALL used fields between two receipts:
    status, blockNumber, from, to, gasUsed, effectiveGasPrice, logs.
    Fail closed: differing logs same gas must be flagged.
    """
    mismatches = []
    for field in ["status", "blockNumber", "from", "to", "gasUsed", "effectiveGasPrice"]:
        v1 = r1.get(field)
        v2 = r2.get(field)
        if v1 != v2:
            mismatches.append(f"{field}_MISMATCH_{v1}_VS_{v2}")

    logs1 = r1.get("logs", [])
    logs2 = r2.get("logs", [])
    if logs1 != logs2:
        mismatches.append(f"LOGS_CONTENT_MISMATCH_len_{len(logs1)}_vs_{len(logs2)}")

    return (len(mismatches) == 0), mismatches


def scan_and_analyze_v4_ledger(
    actual_spray_accounting_path: Path,
    formal_inputs_path: Optional[Path] = None,
    focus_watchlist_path: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Main pipeline:
    1. Loads actual spray accounting and underlying receipt sources.
    2. Hashes actual inputs independently.
    3. Enumerate successful selected receipts with PoolManager V4 Swaps.
    4. Enforces strict receipt deduplication and fail-closed consistency.
    5. Verifies data conservation: raw touched vs reverted vs success vs V4 subset.
    6. Keeps distinct event / receipt / pool denominators.
    7. Assembles verdicts dynamically without hardcoded sentences.
    """
    if not actual_spray_accounting_path.exists():
        raise FileNotFoundError(f"Missing accounting file: {actual_spray_accounting_path}")

    acc_data = json.loads(actual_spray_accounting_path.read_text())
    base_dir = actual_spray_accounting_path.parent

    # Audit and hash actual input files
    source_files_meta = acc_data.get("source_files", [])
    input_audit = audit_and_hash_source_files(source_files_meta)

    # Load selected tx hashes
    sel_file = base_dir / "heads_signed.jsonl"
    selected_txs: Set[str] = set()
    if sel_file.exists():
        for line in sel_file.open():
            if line.strip():
                selected_txs.add(json.loads(line)["tx_hash"].lower())

    # Load merged pool metadata
    merged_pools, merge_conflicts = load_and_merge_pool_metadata(formal_inputs_path, focus_watchlist_path)

    # Identify receipt source paths from manifest
    receipt_paths: List[Path] = []
    if source_files_meta:
        for sf in source_files_meta:
            sp = Path(sf.get("path", ""))
            if sp.exists():
                receipt_paths.append(sp)

    if not receipt_paths:
        receipt_paths = [base_dir / "pairs_receipts.jsonl"] + [base_dir / f"heads_{i}.jsonl" for i in range(9)] + sorted(base_dir.glob("remaining_*.jsonl"))
        receipt_paths = [p for p in receipt_paths if p.exists()]

    # Counters
    raw_receipt_lines_seen: int = 0
    duplicate_receipt_instances: int = 0
    duplicate_inconsistency_detected: int = 0
    receipts_by_hash: Dict[str, Dict[str, Any]] = {}
    inconsistent_tx_hashes: Set[str] = set()

    for rp in receipt_paths:
        for line in rp.open():
            if not line.strip():
                continue
            raw_receipt_lines_seen += 1
            entry = json.loads(line)
            r = entry.get("receipt")
            if r is None or entry.get("error") is not None:
                continue

            th = str(r.get("transactionHash", "")).lower()
            if selected_txs and th not in selected_txs:
                continue

            if th in receipts_by_hash:
                duplicate_receipt_instances += 1
                prev_r = receipts_by_hash[th]
                eq, mismatches = check_receipt_equality(prev_r, r)
                if not eq:
                    duplicate_inconsistency_detected += 1
                    inconsistent_tx_hashes.add(th)
                    # Fail-closed: do NOT overwrite with last record
            else:
                receipts_by_hash[th] = r

    unique_selected_matched = len(receipts_by_hash)
    missing_receipts_count = len(selected_txs - set(receipts_by_hash.keys())) if selected_txs else 0

    reverted_count: int = 0
    success_count: int = 0
    status_other_count: int = 0

    v4_subset_receipts: List[str] = []
    v4_parsed_rows: List[Dict[str, Any]] = []
    v4_total_swaps_count: int = 0
    unique_v4_pool_ids: Set[str] = set()

    int128_bounds_violations: int = 0
    pool_key_matches: int = 0
    pool_key_mismatches: int = 0
    pool_key_unknown: int = 0
    extra_abi_words_detected: int = 0
    weth_burn_tx_count: int = 0
    multiasset_inventory_tx_count: int = 0

    for th, r in receipts_by_hash.items():
        if th in inconsistent_tx_hashes:
            status_other_count += 1
            continue

        st_val = r.get("status")
        if isinstance(st_val, str):
            status = int(st_val, 16)
        elif isinstance(st_val, int) and not isinstance(st_val, bool):
            status = st_val
        else:
            status = -1

        if status == 0:
            reverted_count += 1
            continue
        elif status == 1:
            success_count += 1
        else:
            status_other_count += 1
            continue

        # Scan logs for strict V4 Swap
        v4_logs_in_tx: List[Dict[str, Any]] = []
        for log in r.get("logs", []):
            is_valid, parsed_swap, err = parse_v4_swap_log(log, configured_pool_manager=V4_POOL_MANAGER)
            if is_valid and parsed_swap:
                v4_logs_in_tx.append(parsed_swap)
                v4_total_swaps_count += 1
                unique_v4_pool_ids.add(parsed_swap["pool_id"])
            elif "DATA_WIDTH_NOT_EXACT_6_WORDS" in err:
                extra_abi_words_detected += 1
            elif "OUT_OF_INT128_BOUNDS" in err:
                int128_bounds_violations += 1

        if not v4_logs_in_tx:
            continue

        v4_subset_receipts.append(th)

        # Extract ERC20 transfers
        target_contract = str(r.get("to") or "").lower()
        tx_from = str(r.get("from") or "").lower()
        ledger_res = extract_erc20_transfers_and_burns(r.get("logs", []), target_contract, tx_from)

        if ledger_res.get("weth_burn_raw", 0) > 0:
            weth_burn_tx_count += 1
        if ledger_res.get("has_multiasset_inventory", False):
            multiasset_inventory_tx_count += 1

        # Check pool keys for V4 swaps
        tx_pool_keys = []
        for s in v4_logs_in_tx:
            pid = s["pool_id"]
            pmeta = merged_pools.get(pid)
            kver = verify_pool_key_mapping(pid, pmeta)
            if kver["status"] == "CONDITIONAL_KEY_MATCH":
                pool_key_matches += 1
            elif kver["status"] == "POOLID_METADATA_MISMATCH":
                pool_key_mismatches += 1
            else:
                pool_key_unknown += 1
            tx_pool_keys.append({"pool_id": pid, "verification": kver})

        # Save parsed row for selected output (aggregate representation)
        if len(v4_parsed_rows) < 1000:
            v4_parsed_rows.append({
                "tx_hash": th,
                "block_number": int(r.get("blockNumber", "0x0"), 16) if isinstance(r.get("blockNumber"), str) else r.get("blockNumber", 0),
                "from": tx_from,
                "to": target_contract,
                "v4_swaps_count": len(v4_logs_in_tx),
                "v4_swaps": v4_logs_in_tx,
                "pool_keys": tx_pool_keys,
                "erc20_actor_ledger": ledger_res,
            })

    # Census old 31 report count: only if actually present in reasons, not default 31
    strict_cash_reasons = acc_data.get("strict_cash_unknown_reasons", {})
    orig_31_cycle_exclusions = strict_cash_reasons.get("v4_not_in_plain_strict_scope", 0)

    discovered_v4_receipt_denominator = len(v4_subset_receipts)
    population_difference = discovered_v4_receipt_denominator - orig_31_cycle_exclusions

    # Conservation verification
    conservation_sum = reverted_count + success_count + status_other_count
    is_dataset_conserved = (conservation_sum == unique_selected_matched)
    conservation_diff = conservation_sum - unique_selected_matched

    # Degeneracy diagnostics
    degenerate_flags: List[str] = []
    if unique_selected_matched == 0:
        degenerate_flags.append("DEGENERATE_TOTAL_RECEIPTS_ZERO")
    if success_count == 0:
        degenerate_flags.append("DEGENERATE_SUCCESS_RECEIPTS_ZERO")
    if discovered_v4_receipt_denominator == 0:
        degenerate_flags.append("DEGENERATE_V4_SUBSET_ZERO")

    # Assemble dynamic verdict dictionary (NO hardcoded sentences)
    verdict_items = {
        "dataset_conserved": is_dataset_conserved,
        "conservation_diff": conservation_diff,
        "raw_receipt_lines_seen": raw_receipt_lines_seen,
        "duplicate_receipt_instances": duplicate_receipt_instances,
        "unique_matched_receipts": unique_selected_matched,
        "reverted_receipts": reverted_count,
        "successful_receipts": success_count,
        "other_status_receipts": status_other_count,
        "missing_receipts_count": missing_receipts_count,
        "discovered_v4_event_count": v4_total_swaps_count,
        "discovered_v4_receipt_denominator": discovered_v4_receipt_denominator,
        "discovered_v4_unique_pools_count": len(unique_v4_pool_ids),
        "original_31_cycle_exclusions": orig_31_cycle_exclusions,
        "population_difference": population_difference,
        "population_ratio": (discovered_v4_receipt_denominator / orig_31_cycle_exclusions) if orig_31_cycle_exclusions > 0 else None,
        "int128_bounds_violations": int128_bounds_violations,
        "pool_key_conditional_matches": pool_key_matches,
        "pool_key_mismatches": pool_key_mismatches,
        "pool_key_unknown": pool_key_unknown,
        "extra_abi_words_detected": extra_abi_words_detected,
        "duplicate_inconsistencies": duplicate_inconsistency_detected,
        "weth_burn_tx_count": weth_burn_tx_count,
        "multiasset_inventory_tx_count": multiasset_inventory_tx_count,
        "native_internal_balances_status": "UNKNOWN",
        "weth_burn_profit_status": "WETH_BURN_NOT_NATIVE_PROFIT",
        "public_router_ownership_claim": "SCOPE_ACTOR_GROUP_NOT_PROOF_OF_DIFFERENT_CONTROLLER",
        "automatic_pnl_allowed": False,
        "degenerate_flags": degenerate_flags,
    }

    # Dynamic verdict statement built from variables
    verdict_items["dynamic_summary_statement"] = (
        f"数据守恒状态={'守恒(差值0)' if is_dataset_conserved else f'不守恒(差值{conservation_diff})'}; "
        f"原始行数={raw_receipt_lines_seen}, 重复实例={duplicate_receipt_instances}; "
        f"成功收据数={success_count}, 失败收据数={reverted_count}; "
        f"V4事件数={v4_total_swaps_count}, V4收据分母={discovered_v4_receipt_denominator}, 唯一池数={len(unique_v4_pool_ids)}; "
        f"原始31排除数={orig_31_cycle_exclusions}, 总体差值={population_difference}; "
        f"PoolKey条件匹配数={pool_key_matches}, 未知数={pool_key_unknown}, 不匹配数={pool_key_mismatches}; "
        f"退化标记={','.join(degenerate_flags) if degenerate_flags else '无退化'}"
    )

    result_payload = {
        "metadata": {
            "window_seconds": acc_data.get("window_seconds"),
            "window_hours": acc_data.get("window_hours"),
            "selected_transactions_input": acc_data.get("selected_transactions"),
        },
        "input_manifest_audit": input_audit,
        "conservation_accounting": {
            "raw_receipt_lines_seen": raw_receipt_lines_seen,
            "duplicate_receipt_instances": duplicate_receipt_instances,
            "unique_selected_matched": unique_selected_matched,
            "reverted_status0": reverted_count,
            "success_status1": success_count,
            "status_other": status_other_count,
            "conservation_check_passed": is_dataset_conserved,
        },
        "population_separation": {
            "discovered_v4_event_count": v4_total_swaps_count,
            "discovered_v4_receipt_denominator": discovered_v4_receipt_denominator,
            "discovered_v4_unique_pools_count": len(unique_v4_pool_ids),
            "original_31_cycle_exclusions": orig_31_cycle_exclusions,
            "difference_count": population_difference,
            "population_ratio": verdict_items["population_ratio"],
            "explanation": "31_IS_INCUMBENT_ARBITRAGE_CYCLE_FILTER_SUBSET_WHILE_DISCOVERED_IS_ALL_CONFIRMED_V4_SWAP_RECEIPTS",
        },
        "v4_swaps_and_key_verification": {
            "total_v4_events_in_window": v4_total_swaps_count,
            "total_v4_receipts_in_window": discovered_v4_receipt_denominator,
            "total_v4_unique_pools_in_window": len(unique_v4_pool_ids),
            "pool_key_conditional_matches": pool_key_matches,
            "pool_key_mismatches": pool_key_mismatches,
            "pool_key_unknown_metadata": pool_key_unknown,
            "extra_abi_words_detected": extra_abi_words_detected,
            "int128_bounds_violations": int128_bounds_violations,
        },
        "erc20_actor_ledger_aggregate": {
            "weth_burn_tx_count": weth_burn_tx_count,
            "multiasset_inventory_tx_count": multiasset_inventory_tx_count,
            "native_internal_balances": "UNKNOWN",
            "weth_burn_profit_interpretation": "BURN_ONLY_NOT_NATIVE_PROFIT",
            "public_router_ownership": "SCOPE_ACTOR_GROUP_NOT_PROOF_OF_DIFFERENT_CONTROLLER",
            "automatic_pnl": "PROHIBITED_UNPRICED_MULTIASSET_AND_MISSING_NATIVE",
        },
        "verdict": verdict_items,
    }

    # Write small JSON output if out_dir specified
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        summary_path = out_dir / "t072_v4_aggregate_summary.json"
        summary_path.write_text(json.dumps(result_payload, indent=2) + "\n")

        rows_path = out_dir / "t072_v4_selected_rows.json"
        rows_path.write_text(json.dumps({
            "selected_rows_count": len(v4_parsed_rows),
            "rows": v4_parsed_rows,
        }, indent=2) + "\n")

        verdict_path = out_dir / "t072_v4_verdict.json"
        verdict_path.write_text(json.dumps(verdict_items, indent=2) + "\n")

    return result_payload


if __name__ == "__main__":
    base_art = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
    acc_p = base_art / "T006e_primary/actual_spray_accounting.json"
    formal_p = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl")
    focus_p = base_art / "T031_focus_inputs/tri3_focus_watchlist.json"
    out_d = base_art / "T072_v4cashledger"

    res = scan_and_analyze_v4_ledger(acc_p, formal_p, focus_p, out_d)
    print(json.dumps(res["verdict"], indent=2))
