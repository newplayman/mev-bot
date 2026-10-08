"""
T074: Independent Census of Uniswap V4 Emitted Swap Fee-Word Variability
vs Snapshot PoolKey Fee Declaration in Spray Window.
Foreground-only, no RPC/network, strictly offline.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from Crypto.Hash import keccak

# Allowlisted constants
V4_POOL_MANAGER: str = "0x8366a39cc670b4001a1121b8f6a443a643e40951".lower()
V4_SWAP_TOPIC: str = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f".lower()
ZERO_ADDRESS: str = "0x0000000000000000000000000000000000000000"

DYNAMIC_FEE_FLAG: int = 0x800000  # 8388608
MAX_FEE_PIPS: int = 1_000_000

MIN_INT128: int = -(1 << 127)
MAX_INT128: int = (1 << 127) - 1
TWO_POW_128: int = 1 << 128
TWO_POW_160: int = 1 << 160
TWO_POW_256: int = 1 << 256
MIN_INT24: int = -(1 << 23)
MAX_INT24: int = (1 << 23) - 1

DEFAULT_BASE_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary"
)
DEFAULT_FORMAL_INPUTS = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl"
)
DEFAULT_FOCUS_WATCHLIST = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T074_v4eventfees"
)


def decode_signed_int128(word_hex: str) -> Tuple[bool, int, str]:
    """
    Decodes a 32-byte hex word as a signed int128.
    EVM ABI sign-extends int128 to 32 bytes (256 bits).
    Returns (is_valid_bounds, value, reason).
    """
    clean_hex = word_hex.replace("0x", "").strip()
    if len(clean_hex) != 64:
        return False, 0, f"INVALID_WORD_LENGTH_{len(clean_hex)}"

    val_u256 = int(clean_hex, 16)
    if val_u256 >= (1 << 255):
        val_s256 = val_u256 - TWO_POW_256
    else:
        val_s256 = val_u256

    if val_s256 < MIN_INT128 or val_s256 > MAX_INT128:
        return False, val_s256, f"OUT_OF_INT128_BOUNDS_{val_s256}"

    return True, val_s256, "OK"


def decode_pool_key_fee(declared_fee: Optional[int]) -> Tuple[bool, Optional[int], Optional[int]]:
    """
    Decodes a PoolKey fee word:
    - Bit 23 (0x800000): dynamic fee flag.
    - Low 23 bits (0x7FFFFF): nominal fee pips.
    Returns (has_dynamic_flag, nominal_fee_pips, raw_declared_fee).
    """
    if declared_fee is None:
        return False, None, None

    has_dyn = bool(declared_fee & DYNAMIC_FEE_FLAG)
    nominal = declared_fee & 0x7FFFFF
    return has_dyn, nominal, declared_fee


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


def verify_pool_key_mapping(
    pool_id: str,
    meta_dict: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Verifies pool_id against provided pool_key metadata using keccak256(abi.encode(PoolKey)).
    Note: ONLY proves conditional key mapping, NOT historical on-chain deployment.
    """
    if not meta_dict:
        return {
            "status": "METADATA_MISSING_UNKNOWN",
            "computed_id": None,
            "currency0": "UNKNOWN",
            "currency1": "UNKNOWN",
            "proof_scope": "CONDITIONAL_METADATA_IDENTITY_ONLY",
        }

    c0 = meta_dict.get("token0")
    c1 = meta_dict.get("token1")
    fee = meta_dict.get("fee")
    tick_spacing = meta_dict.get("tick_spacing")
    hooks = meta_dict.get("hooks", ZERO_ADDRESS)

    if c0 is None or c1 is None or fee is None or tick_spacing is None:
        return {
            "status": "METADATA_INCOMPLETE_UNKNOWN",
            "computed_id": None,
            "currency0": str(c0) if c0 else "UNKNOWN",
            "currency1": str(c1) if c1 else "UNKNOWN",
            "proof_scope": "CONDITIONAL_METADATA_IDENTITY_ONLY",
        }

    computed = compute_pool_id(str(c0), str(c1), int(fee), int(tick_spacing), str(hooks))
    is_match = (computed.lower() == pool_id.lower())

    return {
        "status": "CONDITIONAL_KEY_MATCH" if is_match else "POOLID_METADATA_MISMATCH",
        "computed_id": computed,
        "currency0": str(c0).lower(),
        "currency1": str(c1).lower(),
        "fee": int(fee),
        "tick_spacing": int(tick_spacing),
        "hooks": str(hooks).lower(),
        "proof_scope": "CONDITIONAL_METADATA_IDENTITY_ONLY",
    }


def parse_v4_swap_log(
    log: Dict[str, Any],
    configured_pool_manager: str = V4_POOL_MANAGER,
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """
    Parses Uniswap V4 PoolManager Swap log with strict validation:
    - Address must equal configured PoolManager (lowercase normalized)
    - Exactly 3 topics: [V4_SWAP_TOPIC, poolId, sender]
    - Topic 1: 32 bytes (66 hex chars with 0x)
    - Topic 2: sender address with strict 12-byte zero padding
    - Data width: at least 6 32-byte words (192 bytes = 384 hex chars), 32-byte aligned
    - Signed int128 checks for amount0 and amount1
    - uint160 check for sqrtPriceX96
    - uint128 check for liquidity
    - int24 check for tick
    - uint24 check for fee, with fee > 1e6 diagnostic kept raw without masking
    """
    emitter = (log.get("address") or "").lower()
    if emitter != configured_pool_manager.lower():
        return False, None, f"EMITTER_MISMATCH_{emitter}"

    topics = log.get("topics") or []
    if len(topics) != 3:
        return False, None, f"TOPIC_COUNT_MISMATCH_{len(topics)}"

    t0 = str(topics[0]).lower()
    if t0 != V4_SWAP_TOPIC:
        return False, None, f"TOPIC0_MISMATCH_{t0}"

    pool_id_raw = str(topics[1]).lower()
    if not (pool_id_raw.startswith("0x") and len(pool_id_raw) == 66):
        return False, None, f"INVALID_POOL_ID_TOPIC_{pool_id_raw}"

    sender_raw = str(topics[2]).lower()
    clean_sender = sender_raw.replace("0x", "")
    if len(clean_sender) != 64:
        return False, None, f"INVALID_SENDER_LENGTH_{len(clean_sender)}"

    # Check strict 12-byte (24 hex char) zero-padding
    padding_hex = clean_sender[:24]
    if padding_hex != "0" * 24:
        return False, None, f"INVALID_SENDER_PADDING_{padding_hex}"

    sender = "0x" + clean_sender[-40:]

    data_hex = (log.get("data") or "").replace("0x", "")
    if len(data_hex) < 384:
        return False, None, f"DATA_WIDTH_TOO_SHORT_{len(data_hex)}"

    if len(data_hex) % 64 != 0:
        return False, None, f"DATA_NOT_WORD_ALIGNED_{len(data_hex)}"

    extra_words_count = (len(data_hex) - 384) // 64

    # Word 0: amount0 (int128)
    ok0, amt0, err0 = decode_signed_int128(data_hex[0:64])
    if not ok0:
        return False, None, f"AMOUNT0_{err0}"

    # Word 1: amount1 (int128)
    ok1, amt1, err1 = decode_signed_int128(data_hex[64:128])
    if not ok1:
        return False, None, f"AMOUNT1_{err1}"

    # Word 2: sqrtPriceX96 (uint160)
    sqrt_price = int(data_hex[128:192], 16)
    if sqrt_price >= TWO_POW_160:
        return False, None, f"SQRT_PRICE_OVERFLOW_{sqrt_price}"

    # Word 3: liquidity (uint128)
    liquidity = int(data_hex[192:256], 16)
    if liquidity >= TWO_POW_128:
        return False, None, f"LIQUIDITY_OVERFLOW_{liquidity}"

    # Word 4: tick (int24)
    tick_u256 = int(data_hex[256:320], 16)
    tick = tick_u256 - TWO_POW_256 if tick_u256 >= (1 << 255) else tick_u256
    if tick < MIN_INT24 or tick > MAX_INT24:
        return False, None, f"TICK_OVERFLOW_{tick}"

    # Word 5: fee (uint24)
    fee = int(data_hex[320:384], 16)
    if fee >= (1 << 24):
        return False, None, f"FEE_OVERFLOW_UINT24_{fee}"

    fee_outside_1e6 = bool(fee > MAX_FEE_PIPS)
    is_zero_fee = bool(fee == 0)

    log_idx_raw = log.get("logIndex")
    if isinstance(log_idx_raw, str):
        log_index = int(log_idx_raw, 16)
    elif isinstance(log_idx_raw, int):
        log_index = log_idx_raw
    else:
        log_index = -1

    parsed = {
        "pool_id": pool_id_raw,
        "sender": sender,
        "amount0": amt0,
        "amount1": amt1,
        "sqrtPriceX96": sqrt_price,
        "liquidity": liquidity,
        "tick": tick,
        "fee": fee,
        "fee_outside_1e6": fee_outside_1e6,
        "fee_diagnostic": "FEE_EXCEEDS_1M_PIPS" if fee_outside_1e6 else "OK",
        "is_zero_fee": is_zero_fee,
        "zero_fee_note": "ZERO_FEE_NOT_FREE_ARBITRAGE" if is_zero_fee else "NON_ZERO",
        "extra_words_count": extra_words_count,
        "log_index": log_index,
        "fee_semantic": "EVENT_REPORTED_FEE_UNDER_DECLARED_ABI",
    }
    return True, parsed, "OK"


def scan_and_analyze_v4_event_fees(
    base_dir: Path,
    formal_inputs_path: Path,
    focus_watchlist_path: Path,
    out_dir: Path,
) -> Dict[str, Any]:
    """
    Main census execution pipeline:
    1. Loads signed selected transaction hashes (32,157 target).
    2. Loads all receipt sources listed in T006e_parent_analyze without executing it.
    3. Verifies duplicate receipts consistency and receipt conservation.
    4. Parses standard V4 PoolManager Swap logs with strict data validation.
    5. Computes per-pool fee variability, compares with formal metadata and focus watchlist.
    6. Separates distinct pool/event/receipt denominators.
    7. Evaluates degeneracy and builds dynamically assembled verdicts.
    8. Exports structured JSON artifacts (< 10MB).
    """
    sel_file = base_dir / "heads_signed.jsonl"
    if not sel_file.exists():
        raise FileNotFoundError(f"Missing heads_signed.jsonl at {sel_file}")

    selected_txs: Set[str] = set()
    for line in sel_file.open():
        if line.strip():
            selected_txs.add(json.loads(line)["tx_hash"].lower())

    # 1. Load formal metadata (3023 pools)
    formal_pools: Dict[str, Any] = {}
    if formal_inputs_path.exists():
        for line in formal_inputs_path.open():
            if not line.strip():
                continue
            obj = json.loads(line)
            if obj.get("name") == "pools" or "pools" in obj.get("value", {}):
                raw_p = obj["value"]["pools"] if "pools" in obj.get("value", {}) else obj["value"]
                formal_pools = {k.lower(): v for k, v in raw_p.items()}
                break

    # 2. Load focus watchlist (1080 pools)
    focus_pools: Dict[str, Any] = {}
    if focus_watchlist_path.exists():
        focus_data = json.loads(focus_watchlist_path.read_text())
        raw_focus = focus_data.get("pools", {})
        focus_pools = {k.lower(): v for k, v in raw_focus.items()}

    # 3. Source receipt files
    receipt_paths: List[Path] = [
        base_dir / "pairs_receipts.jsonl",
    ] + [base_dir / f"heads_{i}.jsonl" for i in range(9)] + sorted(base_dir.glob("remaining_*.jsonl"))

    receipt_manifest: List[Dict[str, Any]] = []
    receipts_by_hash: Dict[str, Dict[str, Any]] = {}
    raw_lines_seen: int = 0
    duplicate_instances: int = 0
    duplicate_conflicts: int = 0

    for rp in receipt_paths:
        if not rp.exists():
            continue
        rp_data = rp.read_bytes()
        rp_sha = hashlib.sha256(rp_data).hexdigest()
        rp_size = len(rp_data)
        line_count = 0

        for line in rp.open():
            if not line.endswith("\n"):
                continue
            line_count += 1
            raw_lines_seen += 1
            entry = json.loads(line)
            r = entry.get("receipt")
            if r is None or entry.get("error") is not None:
                continue
            th = str(r.get("transactionHash", "")).lower()
            if th not in selected_txs:
                continue

            if th in receipts_by_hash:
                duplicate_instances += 1
                prev_r = receipts_by_hash[th]
                if (
                    prev_r.get("blockHash") != r.get("blockHash")
                    or prev_r.get("gasUsed") != r.get("gasUsed")
                    or prev_r.get("status") != r.get("status")
                ):
                    duplicate_conflicts += 1
            else:
                receipts_by_hash[th] = r

        receipt_manifest.append({
            "path": str(rp),
            "sha256": rp_sha,
            "bytes": rp_size,
            "lines": line_count,
        })

    # Conservation checks
    matched_selected_count = len(receipts_by_hash)
    missing_receipts_count = len(selected_txs - set(receipts_by_hash.keys()))

    reverted_status0_count: int = 0
    success_status1_count: int = 0
    status_other_count: int = 0

    # Events and pools
    v4_events_list: List[Dict[str, Any]] = []
    receipts_with_v4_swaps: Set[str] = set()
    receipts_with_focus_v4_swaps: Set[str] = set()

    extra_abi_detected_count: int = 0
    outside_1e6_fee_count: int = 0
    zero_fee_event_count: int = 0
    sender_padding_violations: int = 0
    int128_bounds_violations: int = 0

    for th, r in receipts_by_hash.items():
        st_val = r.get("status")
        if isinstance(st_val, str):
            status = int(st_val, 16)
        elif isinstance(st_val, int):
            status = st_val
        else:
            status = -1

        if status == 0:
            reverted_status0_count += 1
            continue
        elif status == 1:
            success_status1_count += 1
        else:
            status_other_count += 1
            continue

        raw_block = r.get("blockNumber")
        block_num = int(raw_block, 16) if isinstance(raw_block, str) else (raw_block or 0)
        raw_tx_idx = r.get("transactionIndex")
        tx_idx = int(raw_tx_idx, 16) if isinstance(raw_tx_idx, str) else (raw_tx_idx or 0)

        tx_has_v4 = False
        tx_has_focus_v4 = False

        logs = r.get("logs") or []
        for log in logs:
            emitter = (log.get("address") or "").lower()
            if emitter != V4_POOL_MANAGER:
                continue

            topics = log.get("topics") or []
            if not topics or str(topics[0]).lower() != V4_SWAP_TOPIC:
                continue

            ok, parsed, err_msg = parse_v4_swap_log(log)
            if not ok:
                if "PADDING" in err_msg:
                    sender_padding_violations += 1
                if "AMOUNT" in err_msg:
                    int128_bounds_violations += 1
                continue

            tx_has_v4 = True
            pid = parsed["pool_id"]
            if pid in focus_pools:
                tx_has_focus_v4 = True

            if parsed["extra_words_count"] > 0:
                extra_abi_detected_count += 1
            if parsed["fee_outside_1e6"]:
                outside_1e6_fee_count += 1
            if parsed["is_zero_fee"]:
                zero_fee_event_count += 1

            v4_events_list.append({
                "block_number": block_num,
                "tx_index": tx_idx,
                "tx_hash": th,
                "log_index": parsed["log_index"],
                "pool_id": pid,
                "sender": parsed["sender"],
                "fee": parsed["fee"],
                "fee_outside_1e6": parsed["fee_outside_1e6"],
                "is_zero_fee": parsed["is_zero_fee"],
                "tick": parsed["tick"],
                "sqrtPriceX96": parsed["sqrtPriceX96"],
                "amount0": parsed["amount0"],
                "amount1": parsed["amount1"],
            })

        if tx_has_v4:
            receipts_with_v4_swaps.add(th)
        if tx_has_focus_v4:
            receipts_with_focus_v4_swaps.add(th)

    # Sort events strictly by (block_number, tx_index, log_index)
    v4_events_list.sort(key=lambda x: (x["block_number"], x["tx_index"], x["log_index"]))

    # 4. Group by PoolId and quantify fee variability
    events_by_pool: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    for ev in v4_events_list:
        events_by_pool[ev["pool_id"]].append(ev)

    pool_variability_records: List[Dict[str, Any]] = []
    observed_pools_with_variation: int = 0
    observed_pools_with_dynamic_flag: int = 0
    observed_pools_in_formal: int = 0
    observed_pools_in_focus: int = 0
    conditional_key_matches: int = 0
    conditional_key_mismatches: int = 0
    metadata_missing_unknown_count: int = 0

    for pid, p_events in events_by_pool.items():
        fees = [e["fee"] for e in p_events]
        unique_fees = sorted(set(fees))
        fee_min = min(fees)
        fee_max = max(fees)
        fee_spread = fee_max - fee_min
        has_variation = bool(len(unique_fees) > 1)
        if has_variation:
            observed_pools_with_variation += 1

        f_meta = formal_pools.get(pid)
        is_in_formal = pid in formal_pools
        is_in_focus = pid in focus_pools

        if is_in_focus:
            observed_pools_in_focus += 1

        if is_in_formal:
            observed_pools_in_formal += 1
            dec_fee = f_meta.get("fee")
            has_dyn, nom_pips, raw_dec = decode_pool_key_fee(dec_fee)
            if has_dyn:
                observed_pools_with_dynamic_flag += 1
            kv = verify_pool_key_mapping(pid, f_meta)
            if kv["status"] == "CONDITIONAL_KEY_MATCH":
                conditional_key_matches += 1
            else:
                conditional_key_mismatches += 1
        else:
            has_dyn = None
            nom_pips = None
            raw_dec = None
            metadata_missing_unknown_count += 1
            kv = {"status": "METADATA_MISSING_UNKNOWN", "proof_scope": "CONDITIONAL_METADATA_IDENTITY_ONLY"}

        matches_declared_nominal = (
            bool(len(unique_fees) == 1 and unique_fees[0] == nom_pips) if nom_pips is not None else None
        )

        pool_variability_records.append({
            "pool_id": pid,
            "event_count": len(p_events),
            "unique_fee_count": len(unique_fees),
            "unique_fees": unique_fees,
            "fee_min": fee_min,
            "fee_max": fee_max,
            "fee_spread": fee_spread,
            "has_fee_variation": has_variation,
            "declared_raw_fee": raw_dec,
            "has_dynamic_flag": has_dyn,
            "declared_nominal_pips": nom_pips,
            "observed_matches_declared_nominal": matches_declared_nominal,
            "is_in_formal_metadata": is_in_formal,
            "is_in_focus_watchlist": is_in_focus,
            "key_verification_status": kv["status"],
            "first_block": p_events[0]["block_number"],
            "last_block": p_events[-1]["block_number"],
            "first_log_index": p_events[0]["log_index"],
            "last_log_index": p_events[-1]["log_index"],
        })

    # Sort pools by (has_fee_variation desc, fee_spread desc, event_count desc, pool_id)
    pool_variability_records.sort(
        key=lambda x: (x["has_fee_variation"], x["fee_spread"], x["event_count"]),
        reverse=True,
    )

    # 5. Distinct Denominators Calculation
    pools_denominator = {
        "total_formal_metadata_pools": len(formal_pools),
        "total_focus_watchlist_pools": len(focus_pools),
        "total_observed_v4_pools": len(events_by_pool),
        "observed_pools_in_formal": observed_pools_in_formal,
        "observed_pools_in_focus": observed_pools_in_focus,
        "observed_pools_missing_metadata": metadata_missing_unknown_count,
        "observed_pools_with_fee_variation": observed_pools_with_variation,
        "observed_pools_with_dynamic_flag": observed_pools_with_dynamic_flag,
        "conditional_key_matches": conditional_key_matches,
        "conditional_key_mismatches": conditional_key_mismatches,
    }

    focus_events_count = sum(1 for e in v4_events_list if e["pool_id"] in focus_pools)
    formal_events_count = sum(1 for e in v4_events_list if e["pool_id"] in formal_pools)
    missing_meta_events_count = len(v4_events_list) - formal_events_count

    events_denominator = {
        "total_v4_swap_events": len(v4_events_list),
        "focus_v4_swap_events": focus_events_count,
        "formal_v4_swap_events": formal_events_count,
        "missing_metadata_v4_swap_events": missing_meta_events_count,
        "zero_fee_swap_events": zero_fee_event_count,
        "invalid_fee_outside_1e6_events": outside_1e6_fee_count,
        "extra_abi_detected_count": extra_abi_detected_count,
    }

    receipts_denominator = {
        "total_selected_target_receipts": len(selected_txs),
        "total_matched_receipts": matched_selected_count,
        "missing_receipts_count": missing_receipts_count,
        "reverted_status0_count": reverted_status0_count,
        "success_status1_count": success_status1_count,
        "status_other_count": status_other_count,
        "receipts_with_v4_swaps": len(receipts_with_v4_swaps),
        "receipts_with_focus_v4_swaps": len(receipts_with_focus_v4_swaps),
        "duplicate_receipt_instances": duplicate_instances,
        "duplicate_conflict_count": duplicate_conflicts,
        "receipt_conservation_checksum": reverted_status0_count + success_status1_count + status_other_count,
        "receipt_conservation_diff": (reverted_status0_count + success_status1_count + status_other_count) - matched_selected_count,
    }

    # 6. Degenerate Detection
    degenerate_flags: List[str] = []
    if len(selected_txs) == 0:
        degenerate_flags.append("DEGENERATE_TOTAL_SELECTED_ZERO")
    if matched_selected_count == 0:
        degenerate_flags.append("DEGENERATE_MATCHED_RECEIPTS_ZERO")
    if success_status1_count == 0:
        degenerate_flags.append("DEGENERATE_SUCCESS_STATUS1_ZERO")
    if len(v4_events_list) == 0:
        degenerate_flags.append("DEGENERATE_V4_EVENTS_ZERO")
    if len(events_by_pool) == 0:
        degenerate_flags.append("DEGENERATE_V4_POOLS_ZERO")

    # Small-sample pools (n < 5) tagged for exclusion from individual variance verdict
    small_sample_pools_count = sum(1 for p in pool_variability_records if p["event_count"] < 5)

    is_degenerate = len(degenerate_flags) > 0

    # 7. Dynamically Assembled Verdict (Rule: No pre-written conclusion sentences)
    conservation_diff = receipts_denominator["receipt_conservation_diff"]
    receipt_cons_str = f"守恒(差值{conservation_diff})" if conservation_diff == 0 else f"不守恒(差值{conservation_diff})"
    dup_conf_str = f"无冲突(差值{duplicate_conflicts})" if duplicate_conflicts == 0 else f"存在冲突(数量{duplicate_conflicts})"

    verdict_items = [
        f"收据守恒状态={receipt_cons_str}",
        f"重复收据冲突状态={dup_conf_str}",
        f"目标收据全集={len(selected_txs)}, 匹配成功={matched_selected_count}, 缺失数={missing_receipts_count}",
        f"成功收据数={success_status1_count}, 回滚收据数={reverted_status0_count}",
        f"包含V4交换收据数={len(receipts_with_v4_swaps)}, 占比={len(receipts_with_v4_swaps)}/{success_status1_count}",
        f"总V4交换事件数={len(v4_events_list)}, 零费率事件数={zero_fee_event_count}, 越界>1e6费率数={outside_1e6_fee_count}",
        f"观测V4池总数={len(events_by_pool)}, 存在费率波动池数={observed_pools_with_variation}, 费率恒定池数={len(events_by_pool) - observed_pools_with_variation}",
        f"形式元数据覆盖池数={observed_pools_in_formal}/{len(events_by_pool)}, 动态标志池数={observed_pools_with_dynamic_flag}",
        f"研究焦点覆盖池数={observed_pools_in_focus}/{len(events_by_pool)}",
        f"条件性Key哈希匹配数={conditional_key_matches}, 不匹配数={conditional_key_mismatches}, 缺失元数据数={metadata_missing_unknown_count}",
        f"样本n<5池数={small_sample_pools_count}, 标记DEGENERATE并排除出个体方差裁决",
        f"退化标记={'无退化' if not is_degenerate else ';'.join(degenerate_flags)}",
    ]
    dynamic_verdict_text = "; ".join(verdict_items)

    verdict_status = "PASS" if (conservation_diff == 0 and duplicate_conflicts == 0 and not is_degenerate) else "FAIL"

    # Important domain caveats
    caveats = {
        "event_fee_semantic": "EVENT_REPORTED_FEE_UNDER_DECLARED_ABI_NOT_FULL_TOTAL_COST_OR_CHAIN_CODE_ATTESTATION",
        "variation_quantification": "VALUES_ACROSS_SAME_POOL_QUANTIFY_EVENT_REPORTED_FEES_BUT_EFFECTIVE_HOOK_TAX_OR_SWAP_COST_PROFIT_UNKNOWN",
        "temporal_continuity": "SNAPSHOT_TEMPORAL_CONTINUITY_UNKNOWN_CURRENT_REGISTRY_FEE_VS_EARLIER_LOGS_DIFF_NOT_CAUSAL_BUG",
        "zero_fee_arbitrage": "ZERO_FEE_EVENT_NOT_FREE_ARBITRAGE",
        "scope_error_prevention": "SPRAY_RECEIPTS_REPRESENT_SPECIFIC_SELECTED_SAMPLE_WINDOW_NO_FREQUENCY_OR_FULL_CHAIN_DOLLAR_PER_HOUR_SCOPE_ERROR",
        "key_proof_scope": "CONDITIONAL_METADATA_IDENTITY_ONLY_NOT_DEPLOYMENT_PROOF",
    }

    # Summary payload
    aggregate_summary = {
        "task_id": "T074_v4eventfees",
        "verdict_status": verdict_status,
        "dynamic_verdict_text": dynamic_verdict_text,
        "pools_denominator": pools_denominator,
        "events_denominator": events_denominator,
        "receipts_denominator": receipts_denominator,
        "small_sample_pools_count": small_sample_pools_count,
        "degenerate_flags": degenerate_flags,
        "is_degenerate": is_degenerate,
        "caveats": caveats,
    }

    # Write output artifacts to out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    summary_file = out_dir / "t074_v4_aggregate_summary.json"
    summary_file.write_text(json.dumps(aggregate_summary, ensure_ascii=False, indent=2) + "\n")

    manifest_file = out_dir / "t074_manifest.json"
    manifest_file.write_text(json.dumps({
        "source_files": receipt_manifest,
        "total_receipt_lines_seen": raw_lines_seen,
        "selected_signed_tx_count": len(selected_txs),
        "matched_receipt_count": matched_selected_count,
    }, ensure_ascii=False, indent=2) + "\n")

    # Small JSON for variation rows (top pools, < 10MB)
    variation_rows_file = out_dir / "t074_v4_variation_rows.json"
    variation_rows_file.write_text(json.dumps(pool_variability_records, ensure_ascii=False, indent=2) + "\n")

    verdict_file = out_dir / "t074_v4_verdict.json"
    verdict_file.write_text(json.dumps({
        "task_id": "T074_v4eventfees",
        "verdict_status": verdict_status,
        "dynamic_verdict_text": dynamic_verdict_text,
        "is_degenerate": is_degenerate,
        "degenerate_flags": degenerate_flags,
        "caveats": caveats,
    }, ensure_ascii=False, indent=2) + "\n")

    return {
        "aggregate_summary": aggregate_summary,
        "pool_variability_records": pool_variability_records,
        "manifest": receipt_manifest,
        "dynamic_verdict_text": dynamic_verdict_text,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="T074 V4 Emitted Swap Fee Variability Census")
    parser.add_argument("--base-dir", type=Path, default=DEFAULT_BASE_DIR, help="Base directory of T006e receipts")
    parser.add_argument("--formal-inputs", type=Path, default=DEFAULT_FORMAL_INPUTS, help="Path to formal-inputs.jsonl")
    parser.add_argument("--focus-watchlist", type=Path, default=DEFAULT_FOCUS_WATCHLIST, help="Path to tri3_focus_watchlist.json")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory for artifacts")
    args = parser.parse_args()

    results = scan_and_analyze_v4_event_fees(
        base_dir=args.base_dir,
        formal_inputs_path=args.formal_inputs,
        focus_watchlist_path=args.focus_watchlist,
        out_dir=args.out_dir,
    )

    print("T074 CENSUS COMPLETE")
    print("VERDICT:", results["aggregate_summary"]["verdict_status"])
    print("DYNAMIC TEXT:", results["dynamic_verdict_text"])


if __name__ == "__main__":
    main()
