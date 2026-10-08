"""
T072: Independent Census of Signed Uniswap V4 Cash Asset Ledger Exposure in Spray Window.
Strictly offline, foreground-only, no RPC/network.
"""

from typing import Dict, Any, List, Tuple, Optional, Set
from pathlib import Path
import json
import collections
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
    # Convert from 256-bit 2's complement
    if val_u256 >= (1 << 255):
        val_s256 = val_u256 - TWO_POW_256
    else:
        val_s256 = val_u256
    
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
    log: Dict[str, Any],
    configured_pool_manager: str = V4_POOL_MANAGER,
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """
    Parses Uniswap V4 PoolManager Swap log with strict validation:
    - Address must equal configured PoolManager
    - Exactly 3 topics: [V4_SWAP_TOPIC, poolId, sender]
    - Data width: at least 6 32-byte words (192 bytes = 384 hex chars)
    - Signed int128 checks for amount0 and amount1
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
    if not (sender_raw.startswith("0x") and len(sender_raw) == 66):
        return False, None, f"INVALID_SENDER_TOPIC_{sender_raw}"
    sender = "0x" + sender_raw[-40:]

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
    if sqrt_price >= (1 << 160):
        return False, None, f"SQRT_PRICE_OVERFLOW_{sqrt_price}"

    # Word 3: liquidity (uint128)
    liquidity = int(data_hex[192:256], 16)
    if liquidity >= TWO_POW_128:
        return False, None, f"LIQUIDITY_OVERFLOW_{liquidity}"

    # Word 4: tick (int24)
    tick_u256 = int(data_hex[256:320], 16)
    tick = tick_u256 - TWO_POW_256 if tick_u256 >= (1 << 255) else tick_u256
    if tick < -(1 << 23) or tick > ((1 << 23) - 1):
        return False, None, f"TICK_OVERFLOW_{tick}"

    # Word 5: fee (uint24)
    fee = int(data_hex[320:384], 16)
    if fee >= (1 << 24):
        return False, None, f"FEE_OVERFLOW_{fee}"

    parsed = {
        "pool_id": pool_id_raw,
        "sender": sender,
        "amount0": amt0,
        "amount1": amt1,
        "sqrtPriceX96": sqrt_price,
        "liquidity": liquidity,
        "tick": tick,
        "fee": fee,
        "extra_words_count": extra_words_count,
        "log_index": log.get("logIndex"),
    }
    return True, parsed, "OK"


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
            "proof_scope": "CONDITIONAL_KEY_MAPPING_ONLY",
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
            "proof_scope": "CONDITIONAL_KEY_MAPPING_ONLY",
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
        "proof_scope": "CONDITIONAL_KEY_MAPPING_ONLY",
    }


def extract_erc20_transfers_and_burns(
    logs: List[Dict[str, Any]],
    target_contract: str,
    tx_from: str,
) -> Dict[str, Any]:
    """
    Extracts ERC20 Transfer events, balances by token for target_contract and tx_from,
    and token mints / burns.
    - Native ETH balance is UNKNOWN (internal native balances absent from receipt logs).
    - WETH burn is NOT native profit.
    """
    target = target_contract.lower() if target_contract else ""
    sender = tx_from.lower() if tx_from else ""

    target_balance_deltas: Dict[str, int] = collections.defaultdict(int)
    from_balance_deltas: Dict[str, int] = collections.defaultdict(int)
    mints_by_token: Dict[str, int] = collections.defaultdict(int)
    burns_by_token: Dict[str, int] = collections.defaultdict(int)
    all_transfer_records: List[Dict[str, Any]] = []

    for log in logs:
        topics = log.get("topics") or []
        if len(topics) == 3 and str(topics[0]).lower() == ERC20_TRANSFER_TOPIC:
            token_addr = (log.get("address") or "").lower()
            data_str = (log.get("data") or "").replace("0x", "")
            if len(data_str) < 64:
                continue
            val = int(data_str[:64], 16)
            f_addr = "0x" + str(topics[1])[-40:].lower()
            t_addr = "0x" + str(topics[2])[-40:].lower()

            all_transfer_records.append({
                "token": token_addr,
                "from": f_addr,
                "to": t_addr,
                "value": val,
            })

            # Check mint / burn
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

    # Multi-asset inventory / net unpriced status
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


def scan_and_analyze_v4_ledger(
    actual_spray_accounting_path: Path,
    formal_inputs_path: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Main pipeline:
    1. Loads actual spray accounting and underlying receipt sources.
    2. Enumerate successful selected receipts with PoolManager V4 Swaps.
    3. Verifies data conservation: raw touched vs reverted vs success vs V4 subset.
    4. Compares discovered denominator against original 31 cycle exclusions (separate populations).
    5. Evaluates conditional key mappings and actor ledgers.
    6. Assembles verdicts dynamically without hardcoded sentences.
    """
    if not actual_spray_accounting_path.exists():
        raise FileNotFoundError(f"Missing accounting file: {actual_spray_accounting_path}")

    acc_data = json.loads(actual_spray_accounting_path.read_text())
    base_dir = actual_spray_accounting_path.parent

    # Load selected tx hashes
    sel_file = base_dir / "heads_signed.jsonl"
    selected_txs: Set[str] = set()
    if sel_file.exists():
        for line in sel_file.open():
            if line.strip():
                selected_txs.add(json.loads(line)["tx_hash"].lower())
    else:
        # Fallback to selected_transactions count or missing
        selected_txs = set()

    # Load pool metadata from formal-inputs.jsonl if available
    formal_pools: Dict[str, Any] = {}
    if formal_inputs_path and formal_inputs_path.exists():
        for line in formal_inputs_path.open():
            if not line.strip():
                continue
            obj = json.loads(line)
            if obj.get("name") == "pools" or "pools" in obj.get("value", {}):
                formal_pools = obj["value"]["pools"]
                break

    # Identify receipt source paths
    source_files_meta = acc_data.get("source_files", [])
    receipt_paths: List[Path] = []
    if source_files_meta:
        for sf in source_files_meta:
            sp = Path(sf.get("path", ""))
            if sp.exists():
                receipt_paths.append(sp)
    
    if not receipt_paths:
        # Try local default glob
        receipt_paths = [base_dir / "pairs_receipts.jsonl"] + [base_dir / f"heads_{i}.jsonl" for i in range(9)] + sorted(base_dir.glob("remaining_*.jsonl"))
        receipt_paths = [p for p in receipt_paths if p.exists()]

    # Counters
    raw_receipt_lines_seen: int = 0
    duplicate_receipt_instances: int = 0
    duplicate_inconsistency_detected: int = 0
    receipts_by_hash: Dict[str, Dict[str, Any]] = {}

    for rp in receipt_paths:
        for line in rp.open():
            if not line.endswith("\n"):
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
                if (prev_r.get("blockHash") != r.get("blockHash") or
                    prev_r.get("gasUsed") != r.get("gasUsed") or
                    prev_r.get("status") != r.get("status")):
                    duplicate_inconsistency_detected += 1
            else:
                receipts_by_hash[th] = r

    unique_selected_matched = len(receipts_by_hash)
    missing_receipts_count = len(selected_txs - set(receipts_by_hash.keys())) if selected_txs else 0

    reverted_count: int = 0
    success_count: int = 0
    status_other_count: int = 0

    v4_subset_receipts: List[str] = []
    v4_parsed_rows: List[Dict[str, Any]] = []

    int128_bounds_violations: int = 0
    pool_key_matches: int = 0
    pool_key_mismatches: int = 0
    pool_key_unknown: int = 0
    extra_abi_words_detected: int = 0
    weth_burn_tx_count: int = 0
    multiasset_inventory_tx_count: int = 0

    for th, r in receipts_by_hash.items():
        st_val = r.get("status")
        if isinstance(st_val, str):
            status = int(st_val, 16)
        elif isinstance(st_val, int):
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

        # For successful receipts, scan logs for V4 Swap
        v4_logs_in_tx: List[Dict[str, Any]] = []
        for log in r.get("logs", []):
            is_valid, parsed_swap, err = parse_v4_swap_log(log, configured_pool_manager=V4_POOL_MANAGER)
            if is_valid and parsed_swap:
                v4_logs_in_tx.append(parsed_swap)
                if parsed_swap.get("extra_words_count", 0) > 0:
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
            pmeta = formal_pools.get(pid)
            kver = verify_pool_key_mapping(pid, pmeta)
            if kver["status"] == "CONDITIONAL_KEY_MATCH":
                pool_key_matches += 1
            elif kver["status"] == "POOLID_METADATA_MISMATCH":
                pool_key_mismatches += 1
            else:
                pool_key_unknown += 1
            tx_pool_keys.append({"pool_id": pid, "verification": kver})

        # Save parsed row for selected output (small subset / aggregate representation)
        if len(v4_parsed_rows) < 1000:  # Bound size to guarantee << 100MB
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

    # Population separation comparison
    orig_31_cycle_exclusions = acc_data.get("strict_cash_unknown_reasons", {}).get("v4_not_in_plain_strict_scope", 31)
    discovered_v4_denominator = len(v4_subset_receipts)
    population_difference = discovered_v4_denominator - orig_31_cycle_exclusions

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
    if discovered_v4_denominator == 0:
        degenerate_flags.append("DEGENERATE_V4_SUBSET_ZERO")

    # Assemble dynamic verdict sentences (DO NOT hardcode conclusion text)
    verdict_items = {
        "dataset_conserved": is_dataset_conserved,
        "conservation_diff": conservation_diff,
        "unique_matched_receipts": unique_selected_matched,
        "reverted_receipts": reverted_count,
        "successful_receipts": success_count,
        "other_status_receipts": status_other_count,
        "missing_receipts_count": missing_receipts_count,
        "discovered_v4_receipt_denominator": discovered_v4_denominator,
        "original_31_cycle_exclusions": orig_31_cycle_exclusions,
        "population_difference": population_difference,
        "population_ratio": (discovered_v4_denominator / orig_31_cycle_exclusions) if orig_31_cycle_exclusions > 0 else None,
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
        "automatic_pnl_allowed": False,
        "degenerate_flags": degenerate_flags,
    }

    # Build dynamic summary statements
    verdict_items["dynamic_summary_statement"] = (
        f"数据守恒状态={'守恒(差值0)' if is_dataset_conserved else f'不守恒(差值{conservation_diff})'}; "
        f"成功收据数={success_count}, 失败收据数={reverted_count}; "
        f"独立发现V4收据分母={discovered_v4_denominator}, 原始31排除数={orig_31_cycle_exclusions}, "
        f"总体差值={population_difference}; "
        f"PoolKey条件匹配数={pool_key_matches}, 未知数={pool_key_unknown}, 不匹配数={pool_key_mismatches}; "
        f"退化标记={','.join(degenerate_flags) if degenerate_flags else '无退化'}"
    )

    result_payload = {
        "metadata": {
            "window_seconds": acc_data.get("window_seconds"),
            "window_hours": acc_data.get("window_hours"),
            "selected_transactions_input": acc_data.get("selected_transactions"),
        },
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
            "discovered_v4_receipt_denominator": discovered_v4_denominator,
            "original_31_cycle_exclusions": orig_31_cycle_exclusions,
            "difference_count": population_difference,
            "population_ratio": verdict_items["population_ratio"],
            "explanation": "31_IS_INCUMBENT_ARBITRAGE_CYCLE_FILTER_SUBSET_WHILE_DISCOVERED_IS_ALL_CONFIRMED_V4_SWAP_RECEIPTS",
        },
        "v4_swaps_and_key_verification": {
            "total_v4_receipts_in_window": len(v4_subset_receipts),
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
    import sys
    base_art = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
    acc_p = base_art / "T006e_primary/actual_spray_accounting.json"
    formal_p = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl")
    out_d = base_art / "T072_v4cashledger"

    res = scan_and_analyze_v4_ledger(acc_p, formal_p, out_d)
    print(json.dumps(res["verdict"], indent=2))
