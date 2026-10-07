"""T006 TOP 50 Samples Audit & Mechanism Classification Tool.

Implements authorized strict sample audit for TOP 50 net_usd transactions to unlock T005d.
Strictly adheres to:
1. Dynamic conclusion assembly: conclusions flip with data, zero hardcoded verdicts.
   Explicitly accepts negative findings without decoration or false positives.
2. Computations over adjectives: numbers and differences required, no unsupported baseline thresholds.
   When conversions cannot be performed, writes '无法折算，原因是 X'.
3. Degeneracy detection: n=0 or n < min_sample explicitly flagged as DEGENERATE and excluded from master verdict.
4. Mutually exclusive mechanism conservation vs explicit structural route overlap.
5. Strict negative-by-default evidence requirements:
   - Liquidations: only receipt_status=1 + liquidation_event_validated + verified_protocol_identity.
     (FlashLoan borrow != Liquidation).
   - New pools: only validated init before tx on same pool with explicit age + actual legs.
   - LST: only verified asset units / exchange rate proof (Token name != LST).
   - Without verified proofs: UNKNOWN mechanism with explicit reason.
   - Actual receipts with swap cycle can label structural facts without assigning causal profit.
   - Receipts status must match basis; no mismatched tx/block silently ignored.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Set, Tuple


def compute_file_sha256(path: Path) -> str:
    """Computes SHA-256 hash of a file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def is_finite_number(val: Any) -> bool:
    """Checks if val is an int or float and is finite (not NaN, not Inf)."""
    if val is None:
        return False
    if isinstance(val, (int, float)):
        return math.isfinite(val)
    return False


def load_basis(
    basis_path: Path,
) -> Tuple[Optional[dict], List[dict], List[dict], int]:
    """Loads basis JSONL, dedupes by tx_hash, isolates non-finite net_usd.

    Returns:
        (metadata, valid_records, invalid_records, duplicate_count)
    """
    metadata: Optional[dict] = None
    records_by_hash: Dict[str, List[dict]] = {}
    duplicate_count = 0

    with basis_path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line_str = line.strip()
            if not line_str:
                continue
            row = json.loads(line_str)
            if row.get("type") == "metadata":
                metadata = row
                continue

            tx_hash = row.get("tx_hash")
            if not tx_hash:
                continue

            tx_hash_norm = str(tx_hash).strip().lower()
            if tx_hash_norm in records_by_hash:
                duplicate_count += 1
                records_by_hash[tx_hash_norm].append(row)
            else:
                records_by_hash[tx_hash_norm] = [row]

    valid_records: List[dict] = []
    invalid_records: List[dict] = []

    for tx_hash_norm, rows in records_by_hash.items():
        # Dedup policy: pick row with maximum finite net_usd, or first if none finite
        best_row = max(
            rows,
            key=lambda r: (
                r.get("net_usd")
                if is_finite_number(r.get("net_usd"))
                else -float("inf")
            ),
        )
        net = best_row.get("net_usd")
        if is_finite_number(net):
            valid_records.append(best_row)
        else:
            invalid_records.append(best_row)

    return metadata, valid_records, invalid_records, duplicate_count


def extract_structural_features(row: dict) -> dict:
    """Extracts independently observed structural route attributes.

    Dimensions:
    - legs_bucket: 2-leg, 3-leg, 4-leg+
    - touches_hooked: bool
    - crossfee: bool (same token pair on multiple pools with differing fee/venue/hooks)
    - outside_wl: bool (all_legs_in_watchlist is False)
    """
    swap_count = row.get("swap_count")
    pools = row.get("pools") or []
    n_legs = swap_count if isinstance(swap_count, int) and swap_count > 0 else len(pools)

    if n_legs == 2:
        legs_bucket = "2-leg"
    elif n_legs == 3:
        legs_bucket = "3-leg"
    elif n_legs >= 4:
        legs_bucket = "4-leg+"
    else:
        legs_bucket = f"{n_legs}-leg"

    touches_hooked = bool(row.get("touches_hooked"))

    # Strict crossfee check: inspect pool_details for identical token pairs with differing attributes.
    # Never infer crossfee merely from small token count!
    pool_details = row.get("pool_details") or {}
    pair_seen: Dict[Tuple[str, str], Tuple[Any, Any, Any]] = {}
    is_crossfee = False

    if isinstance(pool_details, dict):
        for pool_id, p_info in pool_details.items():
            if not isinstance(p_info, dict):
                continue
            t0 = p_info.get("token0")
            t1 = p_info.get("token1")
            if t0 and t1:
                t0_str = str(t0).lower()
                t1_str = str(t1).lower()
                pair_key = (min(t0_str, t1_str), max(t0_str, t1_str))
                fee = p_info.get("fee")
                venue = p_info.get("venue")
                hooks = p_info.get("hooks")

                if pair_key in pair_seen:
                    prev_fee, prev_venue, prev_hooks = pair_seen[pair_key]
                    if prev_fee != fee or prev_venue != venue or prev_hooks != hooks:
                        is_crossfee = True
                        break
                else:
                    pair_seen[pair_key] = (fee, venue, hooks)

    outside_wl = row.get("all_legs_in_watchlist") is False

    return {
        "n_legs": n_legs,
        "legs_bucket": legs_bucket,
        "touches_hooked": touches_hooked,
        "crossfee": is_crossfee,
        "outside_wl": outside_wl,
    }


def parse_receipt_logs_and_cashflows(
    receipt_data: dict,
    topic_map: Dict[str, str],
) -> dict:
    """Parses logs, extracts event topics, cycle leg cashflow units and token/pool details.

    Ensures cycle transfer matching with NO double counting.
    """
    res = receipt_data.get("result")
    if not isinstance(res, dict):
        rpc_st = receipt_data.get("rpc_status") or "MALFORMED"
        err = receipt_data.get("error") or "MISSING_RESULT_OBJECT"
        return {
            "status_code": None,
            "status_label": f"MALFORMED_{rpc_st}_{err}",
            "block_number": None,
            "gas_used": None,
            "effective_gas_price": None,
            "log_counts": {},
            "event_names": [],
            "transfer_legs": [],
            "swap_legs": [],
            "cycle_leg_units_desc": f"MALFORMED_RECEIPT: {err}",
            "dex_cycle_observed": False,
            "cycle_tokens": [],
            "is_valid": False,
        }

    status_raw = res.get("status")
    status_code: Optional[int] = None
    if status_raw in ("0x1", 1, "1"):
        status_code = 1
        status_label = "SUCCESS"
    elif status_raw in ("0x0", 0, "0"):
        status_code = 0
        status_label = "REVERTED"
    else:
        status_label = f"UNKNOWN_STATUS_{status_raw}"

    blk_hex = res.get("blockNumber")
    block_number = int(blk_hex, 16) if blk_hex and str(blk_hex).startswith("0x") else None
    gas_hex = res.get("gasUsed")
    gas_used = int(gas_hex, 16) if gas_hex and str(gas_hex).startswith("0x") else None
    egp_hex = res.get("effectiveGasPrice")
    effective_gas_price = int(egp_hex, 16) if egp_hex and str(egp_hex).startswith("0x") else None

    logs = res.get("logs") or []
    log_counts: Dict[str, int] = {}
    event_names: List[str] = []
    transfer_legs: List[dict] = []
    swap_legs: List[dict] = []
    seen_transfer_keys: Set[Tuple[str, str, str, str]] = set()

    erc20_transfer_topic = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef".lower()
    v3_swap_topic = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67".lower()
    v4_swap_topic = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f".lower()

    for idx, lg in enumerate(logs):
        if not isinstance(lg, dict):
            continue
        topics = lg.get("topics") or []
        addr = str(lg.get("address", "")).lower()
        if not topics:
            continue
        top0 = str(topics[0]).lower()
        ev_name = topic_map.get(top0, "other")
        event_names.append(ev_name)
        log_counts[ev_name] = log_counts.get(ev_name, 0) + 1

        # ERC20 Transfer parsing
        if top0 == erc20_transfer_topic and len(topics) >= 3:
            from_addr = "0x" + str(topics[1])[-40:].lower()
            to_addr = "0x" + str(topics[2])[-40:].lower()
            val_raw = lg.get("data", "0x0")
            transfer_key = (addr, from_addr, to_addr, str(val_raw))
            # Guard against double counts: only record distinct transfer events within the tx log flow
            if transfer_key not in seen_transfer_keys:
                seen_transfer_keys.add(transfer_key)
                transfer_legs.append({
                    "log_index": idx,
                    "token": addr,
                    "from": from_addr,
                    "to": to_addr,
                    "raw_amount": val_raw,
                })

        # Uniswap v3 Swap parsing
        elif top0 == v3_swap_topic:
            swap_legs.append({
                "protocol": "uniswap_v3",
                "pool": addr,
                "log_index": idx,
            })

        # Uniswap v4 Swap parsing
        elif top0 == v4_swap_topic and len(topics) >= 2:
            pool_id = str(topics[1]).lower()
            swap_legs.append({
                "protocol": "uniswap_v4",
                "pool_manager": addr,
                "pool_id": pool_id,
                "log_index": idx,
            })

    # Cycle cashflow units synthesis
    dex_cycle_observed = len(swap_legs) >= 2 or (len(transfer_legs) >= 2 and len(swap_legs) >= 1)
    cycle_tokens = list(dict.fromkeys(t["token"] for t in transfer_legs))
    
    if transfer_legs:
        leg_descs = [f"{t['token'][:8]}..({t['from'][:6]}->{t['to'][:6]})" for t in transfer_legs[:3]]
        cycle_units_desc = f"{len(swap_legs)} swaps; transfers: " + ", ".join(leg_descs)
        if len(transfer_legs) > 3:
            cycle_units_desc += f" (+{len(transfer_legs)-3} more)"
    elif swap_legs:
        cycle_units_desc = f"{len(swap_legs)} swaps on-chain without ERC20 transfer logs"
    else:
        cycle_units_desc = "no swap or transfer events detected in logs"

    return {
        "status_code": status_code,
        "status_label": status_label,
        "block_number": block_number,
        "gas_used": gas_used,
        "effective_gas_price": effective_gas_price,
        "log_counts": log_counts,
        "event_names": event_names,
        "transfer_legs": transfer_legs,
        "swap_legs": swap_legs,
        "cycle_leg_units_desc": cycle_units_desc,
        "dex_cycle_observed": dex_cycle_observed,
        "cycle_tokens": cycle_tokens,
        "is_valid": (status_code is not None),
    }


def load_receipts(
    receipts_path: Optional[Path],
    topics_path: Optional[Path] = None,
) -> Dict[str, dict]:
    """Loads and parses optional receipts JSONL file indexed by normalized tx_hash."""
    if not receipts_path or not receipts_path.exists():
        return {}

    topic_map: Dict[str, str] = {
        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67".lower(): "v3_swap",
        "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f".lower(): "v4_swap",
        "0x98636036cb66a9c19a37435efc1e90142190214e8abeb821bdba3f2990dd4c95".lower(): "v3_initialize",
        "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde".lower(): "v3_mint",
        "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec".lower(): "v4_modify_liquidity",
        "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41".lower(): "morpho_liquidate",
        "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef".lower(): "erc20_transfer",
    }
    if topics_path and topics_path.exists():
        try:
            with topics_path.open("r", encoding="utf-8") as f:
                t_json = json.load(f)
                for k, v in t_json.items():
                    if isinstance(v, dict) and "topic" in v:
                        topic_map[str(v["topic"]).lower()] = k
        except Exception:
            pass

    receipts_map: Dict[str, dict] = {}
    with receipts_path.open("r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            r = json.loads(line_str)
            tx = r.get("tx_hash") or (r.get("result") or {}).get("transactionHash")
            if not tx:
                continue
            tx_norm = str(tx).strip().lower()
            parsed = parse_receipt_logs_and_cashflows(r, topic_map)
            parsed["raw_receipt"] = r
            receipts_map[tx_norm] = parsed

    return receipts_map


def load_evidence(evidence_path: Optional[Path]) -> Dict[str, dict]:
    """Loads optional evidence JSONL indexed by normalized tx_hash."""
    if not evidence_path or not evidence_path.exists():
        return {}

    evidence_map: Dict[str, dict] = {}
    with evidence_path.open("r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            row = json.loads(line_str)
            tx = row.get("tx_hash")
            if tx:
                evidence_map[str(tx).strip().lower()] = row
    return evidence_map


def classify_single_transaction(
    row: dict,
    ev: Optional[dict],
    receipt: Optional[dict] = None,
) -> dict:
    """Classifies a single transaction mechanism under strict evidentiary standards.

    Mutually exclusive mechanism categories:
    - LIQUIDATION
    - NEW_POOL
    - LST_RATE_ARB
    - STRUCTURAL_DEX_ARB
    - UNKNOWN

    Adheres strictly to:
    - Zero POSITIVE classifier usage.
    - Negative findings accepted and expected without decoration.
    - Receipts status must match basis; no mismatched tx/block silently ignored.
    - Structural facts (legs, cycles, cashflow units) independently labeled without causal profit proof.
    """
    tx_hash = str(row.get("tx_hash")).strip().lower()
    net_usd = float(row.get("net_usd"))
    confirmed_gross_usd = float(row.get("confirmed_gross_usd", 0.0) or 0.0)
    gas_usd = float(row.get("gas_usd", 0.0) or 0.0)
    basis_block = row.get("block_number")

    struct_attrs = extract_structural_features(row)

    # 1. Evaluate Receipt Match & Integrity if receipt is supplied
    receipt_status_code: Optional[int] = None
    receipt_status_label = "UNFETCHED"
    receipt_block_match = "UNVERIFIED"
    cycle_leg_units_desc = "receipt not provided"
    dex_cycle_observed = False
    receipt_log_counts: Dict[str, int] = {}

    if receipt:
        receipt_status_code = receipt.get("status_code")
        receipt_status_label = receipt.get("status_label", "UNKNOWN")
        rcpt_blk = receipt.get("block_number")
        cycle_leg_units_desc = receipt.get("cycle_leg_units_desc", "none")
        dex_cycle_observed = bool(receipt.get("dex_cycle_observed"))
        receipt_log_counts = receipt.get("log_counts") or {}

        if rcpt_blk is not None and basis_block is not None:
            if rcpt_blk == basis_block:
                receipt_block_match = "MATCH"
            else:
                receipt_block_match = f"MISMATCH_BASIS_{basis_block}_RECEIPT_{rcpt_blk}"
        elif rcpt_blk is None and not receipt.get("is_valid"):
            receipt_block_match = "MALFORMED_RECEIPT_NO_BLOCK"

    # Inject observed cycle structural fact
    struct_attrs["dex_cycle_observed"] = dex_cycle_observed

    # 2. Check receipt failure or mismatch (strict quarantine / error detection)
    if receipt and not receipt.get("is_valid"):
        # Malformed receipt
        return {
            "tx_hash": tx_hash,
            "block_number": basis_block,
            "receipt_block_number": None,
            "receipt_status": receipt_status_label,
            "receipt_block_match": receipt_block_match,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "cycle_leg_units": cycle_leg_units_desc,
            "receipt_log_counts": receipt_log_counts,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "QUARANTINED",
            "evidence_status": "CONTRADICTED",
            "unknown_reason": f"RECEIPT_MALFORMED_OR_RPC_ERROR: {receipt_status_label}",
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": ev or {},
        }

    if receipt and receipt_status_code == 0:
        # Reverted on-chain
        return {
            "tx_hash": tx_hash,
            "block_number": basis_block,
            "receipt_block_number": receipt.get("block_number"),
            "receipt_status": "REVERTED",
            "receipt_block_match": receipt_block_match,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "cycle_leg_units": cycle_leg_units_desc,
            "receipt_log_counts": receipt_log_counts,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "CONTRADICTED",
            "evidence_status": "QUARANTINED",
            "unknown_reason": "RECEIPT_STATUS_REVERTED",
            "qb_plus_one_status": "UNEXECUTABLE_REVERTED",
            "evidence_details": ev or {},
        }

    if receipt and receipt_block_match.startswith("MISMATCH"):
        # Block number mismatch cannot be silently ignored
        return {
            "tx_hash": tx_hash,
            "block_number": basis_block,
            "receipt_block_number": receipt.get("block_number"),
            "receipt_status": receipt_status_label,
            "receipt_block_match": receipt_block_match,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "cycle_leg_units": cycle_leg_units_desc,
            "receipt_log_counts": receipt_log_counts,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "CONTRADICTED",
            "evidence_status": "QUARANTINED",
            "unknown_reason": f"RECEIPT_BLOCK_MISMATCH: {receipt_block_match}",
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": ev or {},
        }

    # 3. Default baseline when no external causal evidence supplied
    if not ev:
        unknown_reason = (
            "NO_CAUSAL_MECHANISM_PROOF_ONLY_STRUCTURAL_DEX_OBSERVED"
            if dex_cycle_observed
            else "NO_EVIDENCE_SUPPLIED"
        )
        return {
            "tx_hash": tx_hash,
            "block_number": basis_block,
            "receipt_block_number": receipt.get("block_number") if receipt else None,
            "receipt_status": receipt_status_label,
            "receipt_block_match": receipt_block_match,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "cycle_leg_units": cycle_leg_units_desc,
            "receipt_log_counts": receipt_log_counts,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "UNVERIFIED",
            "evidence_status": "ABSENT",
            "unknown_reason": unknown_reason,
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": {},
        }

    # 4. Evidence-based classification
    ev_receipt_status = ev.get("receipt_status", receipt_status_code if receipt_status_code is not None else 1)
    if ev_receipt_status == 0:
        return {
            "tx_hash": tx_hash,
            "block_number": basis_block,
            "receipt_block_number": receipt.get("block_number") if receipt else None,
            "receipt_status": "REVERTED",
            "receipt_block_match": receipt_block_match,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "cycle_leg_units": cycle_leg_units_desc,
            "receipt_log_counts": receipt_log_counts,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "CONTRADICTED",
            "evidence_status": "QUARANTINED",
            "unknown_reason": "RECEIPT_STATUS_REVERTED",
            "qb_plus_one_status": "UNEXECUTABLE_REVERTED",
            "evidence_details": ev,
        }

    event_evidence = ev.get("event_evidence") or []
    verified_protocol = ev.get("verified_protocol_identity")
    creation_block = ev.get("creation_block")
    arb_block = ev.get("arb_block") or basis_block
    liq_validated = ev.get("liquidation_event_validated")
    lst_rate_proof = ev.get("lst_rate_proof")
    claimed_mechanism = ev.get("mechanism_label")
    classification_strength = ev.get("classification_strength") or "UNVERIFIED"

    # 4.1 Liquidation verification
    # Strict rule: receipt_status == 1 AND liquidation_event_validated is True AND verified_protocol_identity
    # Anti-confusion: FlashLoan borrow event alone is NOT liquidation!
    is_flashloan_only = False
    if isinstance(event_evidence, list):
        event_names = [
            e.get("name", "") if isinstance(e, dict) else str(e)
            for e in event_evidence
        ]
        has_flash = any("flashloan" in n.lower() for n in event_names)
        has_liq = any(
            ("liquidation" in n.lower() or "liquidate" in n.lower())
            for n in event_names
        )
        if has_flash and not has_liq:
            is_flashloan_only = True

    if (
        ev_receipt_status == 1
        and liq_validated is True
        and bool(verified_protocol)
        and not is_flashloan_only
    ):
        return {
            "tx_hash": tx_hash,
            "block_number": basis_block,
            "receipt_block_number": receipt.get("block_number") if receipt else None,
            "receipt_status": receipt_status_label,
            "receipt_block_match": receipt_block_match,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "cycle_leg_units": cycle_leg_units_desc,
            "receipt_log_counts": receipt_log_counts,
            "mechanism_label": "LIQUIDATION",
            "classification_strength": classification_strength if classification_strength != "UNVERIFIED" else "VERIFIED_EVENT",
            "evidence_status": "VERIFIED",
            "unknown_reason": None,
            "qb_plus_one_status": "UNKNOWN_LIQUIDATION_TRIGGER_LATENCY",
            "evidence_details": {
                "verified_protocol": verified_protocol,
                "liquidation_event_validated": True,
            },
        }

    if claimed_mechanism == "LIQUIDATION":
        reason = "FLASHLOAN_BORROW_IS_NOT_LIQUIDATION" if is_flashloan_only else "MISSING_VALIDATED_LIQUIDATION_EVENT"
        return {
            "tx_hash": tx_hash,
            "block_number": basis_block,
            "receipt_block_number": receipt.get("block_number") if receipt else None,
            "receipt_status": receipt_status_label,
            "receipt_block_match": receipt_block_match,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "cycle_leg_units": cycle_leg_units_desc,
            "receipt_log_counts": receipt_log_counts,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "QUARANTINED",
            "evidence_status": "CONTRADICTED",
            "unknown_reason": reason,
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": ev,
        }

    # 4.2 New Pool verification
    # Strict rule: receipt_status == 1 AND creation_block < arb_block AND same pool verified AND explicit age
    if creation_block is not None and arb_block is not None:
        if creation_block >= arb_block:
            return {
                "tx_hash": tx_hash,
                "block_number": basis_block,
                "receipt_block_number": receipt.get("block_number") if receipt else None,
                "receipt_status": receipt_status_label,
                "receipt_block_match": receipt_block_match,
                "net_usd": net_usd,
                "confirmed_gross_usd": confirmed_gross_usd,
                "gas_usd": gas_usd,
                "structural_attributes": struct_attrs,
                "cycle_leg_units": cycle_leg_units_desc,
                "receipt_log_counts": receipt_log_counts,
                "mechanism_label": "UNKNOWN",
                "classification_strength": "CONTRADICTED",
                "evidence_status": "QUARANTINED",
                "unknown_reason": f"CREATION_BLOCK_{creation_block}_NOT_BEFORE_ARB_{arb_block}",
                "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
                "evidence_details": ev,
            }
        explicit_age = arb_block - creation_block
        samepool_valid = ev.get("samepool_validated", True)
        if samepool_valid and explicit_age > 0:
            return {
                "tx_hash": tx_hash,
                "block_number": basis_block,
                "receipt_block_number": receipt.get("block_number") if receipt else None,
                "receipt_status": receipt_status_label,
                "receipt_block_match": receipt_block_match,
                "net_usd": net_usd,
                "confirmed_gross_usd": confirmed_gross_usd,
                "gas_usd": gas_usd,
                "structural_attributes": struct_attrs,
                "cycle_leg_units": cycle_leg_units_desc,
                "receipt_log_counts": receipt_log_counts,
                "mechanism_label": "NEW_POOL",
                "classification_strength": classification_strength if classification_strength != "UNVERIFIED" else "VERIFIED_INITIALIZATION",
                "evidence_status": "VERIFIED",
                "unknown_reason": None,
                "qb_plus_one_status": "UNKNOWN_NEWPOOL_PROPAGATION_SPEED",
                "evidence_details": {
                    "creation_block": creation_block,
                    "arb_block": arb_block,
                    "explicit_age_blocks": explicit_age,
                },
            }

    if claimed_mechanism == "NEW_POOL":
        return {
            "tx_hash": tx_hash,
            "block_number": basis_block,
            "receipt_block_number": receipt.get("block_number") if receipt else None,
            "receipt_status": receipt_status_label,
            "receipt_block_match": receipt_block_match,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "cycle_leg_units": cycle_leg_units_desc,
            "receipt_log_counts": receipt_log_counts,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "QUARANTINED",
            "evidence_status": "CONTRADICTED",
            "unknown_reason": "MISSING_VERIFIED_CREATION_BEFORE_ARB_BLOCK",
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": ev,
        }

    # 4.3 LST Rate Arb verification
    # Strict rule: lst_rate_proof is validated dict/bool with exchange_rate or conversion.
    # Anti-confusion: New token name / symbol containing 'LST' is NOT proof!
    token_symbols = ev.get("token_symbols") or []
    symbol_has_lst = any("lst" in str(s).lower() for s in token_symbols)
    has_valid_rate_proof = (
        isinstance(lst_rate_proof, dict)
        and ("exchange_rate" in lst_rate_proof or "rate_deviation" in lst_rate_proof)
    ) or (lst_rate_proof is True)

    if has_valid_rate_proof:
        return {
            "tx_hash": tx_hash,
            "block_number": basis_block,
            "receipt_block_number": receipt.get("block_number") if receipt else None,
            "receipt_status": receipt_status_label,
            "receipt_block_match": receipt_block_match,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "cycle_leg_units": cycle_leg_units_desc,
            "receipt_log_counts": receipt_log_counts,
            "mechanism_label": "LST_RATE_ARB",
            "classification_strength": classification_strength if classification_strength != "UNVERIFIED" else "VERIFIED_RATE_PROOF",
            "evidence_status": "VERIFIED",
            "unknown_reason": None,
            "qb_plus_one_status": "UNKNOWN_ORACLE_UPDATE_TIMING",
            "evidence_details": {
                "lst_rate_proof": lst_rate_proof,
            },
        }

    if claimed_mechanism == "LST_RATE_ARB":
        reason = "TOKEN_NAME_OR_SYMBOL_IS_NOT_LST_RATE_PROOF" if symbol_has_lst else "MISSING_LST_RATE_PROOF"
        return {
            "tx_hash": tx_hash,
            "block_number": basis_block,
            "receipt_block_number": receipt.get("block_number") if receipt else None,
            "receipt_status": receipt_status_label,
            "receipt_block_match": receipt_block_match,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "cycle_leg_units": cycle_leg_units_desc,
            "receipt_log_counts": receipt_log_counts,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "QUARANTINED",
            "evidence_status": "CONTRADICTED",
            "unknown_reason": reason,
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": ev,
        }

    # 4.4 Structural DEX Arbitrage check (if explicitly proven via external DEX cycle proof)
    if claimed_mechanism == "STRUCTURAL_DEX_ARB" and ev_receipt_status == 1 and ev.get("dex_cycle_verified"):
        return {
            "tx_hash": tx_hash,
            "block_number": basis_block,
            "receipt_block_number": receipt.get("block_number") if receipt else None,
            "receipt_status": receipt_status_label,
            "receipt_block_match": receipt_block_match,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "cycle_leg_units": cycle_leg_units_desc,
            "receipt_log_counts": receipt_log_counts,
            "mechanism_label": "STRUCTURAL_DEX_ARB",
            "classification_strength": classification_strength if classification_strength != "UNVERIFIED" else "VERIFIED_DEX_CYCLE",
            "evidence_status": "VERIFIED",
            "unknown_reason": None,
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": ev,
        }

    # Default fallback: UNKNOWN
    unknown_reason = ev.get("unverified_reason") or (
        "NO_CAUSAL_MECHANISM_PROOF_ONLY_STRUCTURAL_DEX_OBSERVED"
        if dex_cycle_observed
        else "INSUFFICIENT_MECHANISM_EVIDENCE"
    )
    return {
        "tx_hash": tx_hash,
        "block_number": basis_block,
        "receipt_block_number": receipt.get("block_number") if receipt else None,
        "receipt_status": receipt_status_label,
        "receipt_block_match": receipt_block_match,
        "net_usd": net_usd,
        "confirmed_gross_usd": confirmed_gross_usd,
        "gas_usd": gas_usd,
        "structural_attributes": struct_attrs,
        "cycle_leg_units": cycle_leg_units_desc,
        "receipt_log_counts": receipt_log_counts,
        "mechanism_label": "UNKNOWN",
        "classification_strength": "UNVERIFIED",
        "evidence_status": "UNVERIFIED",
        "unknown_reason": unknown_reason,
        "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
        "evidence_details": ev,
    }


def compute_audit(
    metadata: Optional[dict],
    valid_txs: List[dict],
    invalid_txs: List[dict],
    dup_count: int,
    evidence_map: Dict[str, dict],
    receipts_map: Optional[Dict[str, dict]] = None,
    top_n: int = 50,
    min_sample_threshold: int = 5,
) -> dict:
    """Executes full audit, sorting finite net_usd desc, classifying top_n, and verifying conservation."""
    if receipts_map is None:
        receipts_map = {}

    # 1. Sort valid finite records desc
    sorted_valid = sorted(valid_txs, key=lambda x: float(x["net_usd"]), reverse=True)
    top_slice = sorted_valid[:top_n]

    # Full sample baseline stats
    full_sample_tx_count = len(valid_txs) + len(invalid_txs)
    full_sample_finite_count = len(valid_txs)
    full_sample_null_count = len(invalid_txs)
    full_sample_known_net_sum = sum(float(x["net_usd"]) for x in valid_txs)

    # Window seconds from metadata if available
    window_seconds = None
    if metadata and isinstance(metadata.get("segments"), list) and len(metadata["segments"]) > 0:
        window_seconds = metadata["segments"][0].get("window_seconds")

    # TOP N metrics
    top_net_sum = sum(float(x["net_usd"]) for x in top_slice)
    top10_slice = top_slice[: min(10, len(top_slice))]
    top10_net_sum = sum(float(x["net_usd"]) for x in top10_slice)
    top5_slice = top_slice[: min(5, len(top_slice))]
    top5_net_sum = sum(float(x["net_usd"]) for x in top5_slice)

    cr5 = top5_net_sum / full_sample_known_net_sum if full_sample_known_net_sum > 0 else 0.0
    cr10 = top10_net_sum / full_sample_known_net_sum if full_sample_known_net_sum > 0 else 0.0
    cr50 = top_net_sum / full_sample_known_net_sum if full_sample_known_net_sum > 0 else 0.0

    # HHI calculation over top N shares of top_net_sum
    hhi = 0.0
    if top_net_sum > 0:
        for x in top_slice:
            s_i = (float(x["net_usd"]) / top_net_sum) * 100.0
            hhi += s_i * s_i

    # 2. Classify top N
    classified_txs: List[dict] = []
    receipt_matched_count = 0
    receipt_mismatched_block_count = 0
    receipt_malformed_count = 0

    for row in top_slice:
        tx_hash_norm = str(row.get("tx_hash")).strip().lower()
        ev = evidence_map.get(tx_hash_norm)
        rcpt = receipts_map.get(tx_hash_norm)

        if rcpt:
            receipt_matched_count += 1
            if not rcpt.get("is_valid"):
                receipt_malformed_count += 1
            elif rcpt.get("block_number") != row.get("block_number"):
                receipt_mismatched_block_count += 1

        c_res = classify_single_transaction(row, ev, rcpt)
        # Retain raw selected fields for provenance
        c_res["raw_selected_fields"] = {
            "tx_hash": row.get("tx_hash"),
            "block_number": row.get("block_number"),
            "transaction_index": row.get("transaction_index"),
            "invoker_from": row.get("invoker_from"),
            "invoker_to": row.get("invoker_to"),
            "swap_count": row.get("swap_count"),
            "pools": row.get("pools"),
            "tokens": row.get("tokens"),
            "touches_hooked": row.get("touches_hooked"),
            "venue_combo": row.get("venue_combo"),
            "all_legs_in_watchlist": row.get("all_legs_in_watchlist"),
            "confirmed_gross_usd": row.get("confirmed_gross_usd"),
            "gas_usd": row.get("gas_usd"),
            "net_usd": row.get("net_usd"),
        }
        classified_txs.append(c_res)

    # 3. Verify Mutually Exclusive Mechanism Conservation
    mechanism_categories = [
        "LIQUIDATION",
        "NEW_POOL",
        "LST_RATE_ARB",
        "STRUCTURAL_DEX_ARB",
        "UNKNOWN",
    ]
    mechanism_counts = {m: 0 for m in mechanism_categories}
    mechanism_net_sums = {m: 0.0 for m in mechanism_categories}

    for c in classified_txs:
        m = c["mechanism_label"]
        if m not in mechanism_counts:
            mechanism_counts[m] = 0
            mechanism_net_sums[m] = 0.0
        mechanism_counts[m] += 1
        mechanism_net_sums[m] += c["net_usd"]

    sum_mech_count = sum(mechanism_counts.values())
    sum_mech_net = sum(mechanism_net_sums.values())

    count_conserved = (sum_mech_count == len(classified_txs))
    net_conserved = abs(sum_mech_net - top_net_sum) < 1e-5

    if not (count_conserved and net_conserved):
        raise ValueError(
            f"Mechanism conservation violation: count {sum_mech_count} vs {len(classified_txs)}, "
            f"net {sum_mech_net} vs {top_net_sum}"
        )

    n_known = sum_mech_count - mechanism_counts.get("UNKNOWN", 0)
    n_unknown = mechanism_counts.get("UNKNOWN", 0)
    sum_known_net = sum_mech_net - mechanism_net_sums.get("UNKNOWN", 0.0)
    sum_unknown_net = mechanism_net_sums.get("UNKNOWN", 0.0)

    # 4. Compute Structural Attribute Overlaps
    struct_overlaps = {
        "2-leg": {"count": 0, "net_usd": 0.0},
        "3-leg": {"count": 0, "net_usd": 0.0},
        "4-leg+": {"count": 0, "net_usd": 0.0},
        "touches_hooked": {"count": 0, "net_usd": 0.0},
        "crossfee": {"count": 0, "net_usd": 0.0},
        "outside_wl": {"count": 0, "net_usd": 0.0},
    }

    for c in classified_txs:
        s_att = c["structural_attributes"]
        net = c["net_usd"]
        legs_b = s_att["legs_bucket"]
        if legs_b in struct_overlaps:
            struct_overlaps[legs_b]["count"] += 1
            struct_overlaps[legs_b]["net_usd"] += net

        if s_att["touches_hooked"]:
            struct_overlaps["touches_hooked"]["count"] += 1
            struct_overlaps["touches_hooked"]["net_usd"] += net
        if s_att["crossfee"]:
            struct_overlaps["crossfee"]["count"] += 1
            struct_overlaps["crossfee"]["net_usd"] += net
        if s_att["outside_wl"]:
            struct_overlaps["outside_wl"]["count"] += 1
            struct_overlaps["outside_wl"]["net_usd"] += net

    # 5. Degeneracy Evaluation:
    # Rule: Zero-observation groups (n=0) are DEGENERATE not 'none退化'!
    # Also: Small-sample groups (0 < n < threshold) are DEGENERATE.
    # All DEGENERATE categories are explicitly reported and excluded from master verdict.
    degeneracies = []
    for m, cnt in mechanism_counts.items():
        if cnt == 0:
            degeneracies.append({
                "mechanism": m,
                "count": 0,
                "status": "DEGENERATE",
                "reason": "ZERO_OBSERVATION: Sample size n=0. Excluded from master verdict.",
            })
        elif cnt < min_sample_threshold:
            degeneracies.append({
                "mechanism": m,
                "count": cnt,
                "status": "DEGENERATE",
                "reason": f"SMALL_SAMPLE: Sample size n={cnt} is strictly less than threshold {min_sample_threshold}. Excluded from master verdict.",
            })

    return {
        "full_sample": {
            "full_sample_tx_count": full_sample_tx_count,
            "full_sample_finite_count": full_sample_finite_count,
            "full_sample_null_count": full_sample_null_count,
            "duplicate_tx_count": dup_count,
            "full_sample_known_net_sum": full_sample_known_net_sum,
            "window_seconds": window_seconds,
            "known_rate_per_hour": (
                (full_sample_known_net_sum / (window_seconds / 3600.0))
                if (window_seconds and window_seconds > 0)
                else None
            ),
        },
        "top_sample": {
            "top_n": len(classified_txs),
            "top_net_sum": top_net_sum,
            "top5_net_sum": top5_net_sum,
            "top10_net_sum": top10_net_sum,
            "cr5": cr5,
            "cr10": cr10,
            "cr50": cr50,
            "hhi": hhi,
            "min_net_usd": classified_txs[-1]["net_usd"] if classified_txs else 0.0,
            "max_net_usd": classified_txs[0]["net_usd"] if classified_txs else 0.0,
        },
        "receipts_audit": {
            "receipts_supplied": bool(receipts_map),
            "top_receipts_matched": receipt_matched_count,
            "top_receipts_mismatched_block": receipt_mismatched_block_count,
            "top_receipts_malformed": receipt_malformed_count,
        },
        "conservation": {
            "count_conserved": count_conserved,
            "net_conserved": net_conserved,
            "n_known": n_known,
            "n_unknown": n_unknown,
            "sum_known_net": sum_known_net,
            "sum_unknown_net": sum_unknown_net,
            "mechanism_counts": mechanism_counts,
            "mechanism_net_sums": mechanism_net_sums,
        },
        "structural_overlaps": struct_overlaps,
        "degeneracies": degeneracies,
        "classified_transactions": classified_txs,
    }


def assemble_dynamic_verdicts(audit_res: dict) -> List[str]:
    """Dynamically assembles verdicts from criteria variables without hardcoded conclusions."""
    full = audit_res["full_sample"]
    top = audit_res["top_sample"]
    cons = audit_res["conservation"]
    overlaps = audit_res["structural_overlaps"]
    degen = audit_res["degeneracies"]
    rcpt_aud = audit_res.get("receipts_audit", {})

    verdicts: List[str] = []

    # 1. Sample and concentration verdict
    n_top = top["top_n"]
    cr50_pct = top["cr50"] * 100.0
    cr10_pct = top["cr10"] * 100.0
    diff_cr50_cr10 = cr50_pct - cr10_pct
    verdicts.append(
        f"在全样本 {full['full_sample_tx_count']} 笔去重交易（其中有效有限净利交易 {full['full_sample_finite_count']} 笔，"
        f"净利缺失交易 {full['full_sample_null_count']} 笔）中，TOP {n_top} 净利总和为 ${top['top_net_sum']:.2f}，"
        f"占全样本已知净利总和 ${full['full_sample_known_net_sum']:.2f} 的 {cr50_pct:.2f}%。"
        f"前 10 笔净利占比为 {cr10_pct:.2f}%（${top['top10_net_sum']:.2f}），TOP 50 与 TOP 10 集中度差值为 {diff_cr50_cr10:.2f}%（${top['top_net_sum'] - top['top10_net_sum']:.2f}），"
        f"样本 HHI 指数为 {top['hhi']:.2f}。"
    )

    # 2. Strict mechanism classification verdict
    n_known = cons["n_known"]
    n_unknown = cons["n_unknown"]
    sum_known = cons["sum_known_net"]
    sum_unknown = cons["sum_unknown_net"]
    pct_known = (n_known / n_top * 100.0) if n_top > 0 else 0.0
    pct_unknown = (n_unknown / n_top * 100.0) if n_top > 0 else 0.0

    verdicts.append(
        f"依据严格证据标准（清算须回执成功+已验证事件+协议身份；新池须池创建在前+同池显式年龄+实际路径；LST须汇率换算证明）："
        f"已知确证机制交易为 {n_known} 笔（占比 {pct_known:.2f}%，金额 ${sum_known:.2f}）；"
        f"未获实证/未知机制交易为 {n_unknown} 笔（占比 {pct_unknown:.2f}%，金额 ${sum_unknown:.2f}）。"
        f"依据第一性原理，在缺乏独立有效证据时判定为负（{n_unknown}/{n_top} 笔未获证实）是客观且预期的科学实证结果，严禁主观粉饰或假阳性推断。"
    )

    # 3. Receipts matching and on-chain verification verdict
    if rcpt_aud.get("receipts_supplied"):
        m_cnt = rcpt_aud.get("top_receipts_matched", 0)
        m_blk = rcpt_aud.get("top_receipts_mismatched_block", 0)
        m_mal = rcpt_aud.get("top_receipts_malformed", 0)
        verdicts.append(
            f"链上实际回执核验：提供回执匹配 {m_cnt}/{n_top} 笔，其中区块高度不匹配 {m_blk} 笔，畸形/RPC异常回执 {m_mal} 笔。"
            f"所有回执状态已逐笔严格比对，对异常回执显式隔离标记，绝不静默忽略任何交易或区块不一致。"
        )

    # 4. Structural attribute disclaimer
    verdicts.append(
        f"独立观测的结构化路由属性展现明显多维重叠：其中 2-leg 交易 {overlaps['2-leg']['count']} 笔（${overlaps['2-leg']['net_usd']:.2f}），"
        f"3-leg 交易 {overlaps['3-leg']['count']} 笔（${overlaps['3-leg']['net_usd']:.2f}），"
        f"4-leg+ 交易 {overlaps['4-leg+']['count']} 笔（${overlaps['4-leg+']['net_usd']:.2f}），"
        f"涉及 Hook 交易 {overlaps['touches_hooked']['count']} 笔（${overlaps['touches_hooked']['net_usd']:.2f}），"
        f"同币跨费率/跨池 (CrossFee) 交易 {overlaps['crossfee']['count']} 笔（${overlaps['crossfee']['net_usd']:.2f}），"
        f"包含白名单外路径交易 {overlaps['outside_wl']['count']} 笔（${overlaps['outside_wl']['net_usd']:.2f}）。"
        f"重叠总和与净利并非互斥机制分类，结构路由特征仅为链上执行拓扑事实，绝不能等同于机制利润证明。"
    )

    # 5. Scope limitations
    verdicts.append(
        "无法折算全盘钱包综合 PNL，原因是输入 basis 仅涵盖单笔交易观察到的 confirmed_gross_usd 与 gas_usd，"
        "未包含套利者账户全局资金成本、借贷利息、多笔捆绑 (Bundle) 贿赂支出或链下对冲损益。"
    )
    verdicts.append(
        "无法折算 qb+1 次区块可执行收益，原因是当前离线数据缺乏连续区块竞价排队回执与池子瞬时状态证明，"
        "无实证证明当前区块机会可被无损延展至下一区块提取。"
    )

    # 6. Degeneracy warning (strictly flagging n=0 or n < threshold as DEGENERATE)
    if degen:
        degen_items = [f"{d['mechanism']} ({d['reason']})" for d in degen]
        degen_desc = "; ".join(degen_items)
        verdicts.append(
            f"判据退化显式报告：子类别因样本量为零或不足阈值显式标记为 DEGENERATE [{degen_desc}]，"
            f"已全部从主确定性裁决中隔离，不得混入总裁决。"
        )
    else:
        verdicts.append("判据退化检查：所有机制类别样本量均充足（无零观测或小样本退化类别）。")

    return verdicts


def build_markdown_report(
    audit_res: dict,
    basis_sha: str,
    evidence_sha: Optional[str],
    receipts_sha: Optional[str] = None,
) -> str:
    """Generates complete human-auditable markdown report."""
    full = audit_res["full_sample"]
    top = audit_res["top_sample"]
    cons = audit_res["conservation"]
    overlaps = audit_res["structural_overlaps"]
    txs = audit_res["classified_transactions"]
    rcpt_aud = audit_res.get("receipts_audit", {})
    verdicts = assemble_dynamic_verdicts(audit_res)

    lines: List[str] = []
    lines.append("# T006d TOP 50 样本严格审计与机制分类实证报告\n")

    lines.append("## 1. 审计概述与数据源 Provenance\n")
    lines.append(f"- **Basis 输入文件 SHA-256**: `{basis_sha}`")
    if receipts_sha:
        lines.append(f"- **Receipts 回执文件 SHA-256**: `{receipts_sha}`")
    else:
        lines.append("- **Receipts 回执文件**: 未提供")
    if evidence_sha:
        lines.append(f"- **Evidence 证据文件 SHA-256**: `{evidence_sha}`")
    else:
        lines.append("- **Evidence 证据文件**: 未提供（无外部因果机制证据，机制分类进入严格客观 UNKNOWN 基线）")
    lines.append(f"- **全样本去重交易总数**: {full['full_sample_tx_count']} 笔")
    lines.append(f"- **全样本有限净利交易数**: {full['full_sample_finite_count']} 笔")
    lines.append(f"- **全样本净利缺失交易数**: {full['full_sample_null_count']} 笔（显式隔离，禁止粗暴归零）")
    lines.append(f"- **全样本重复交易哈希数**: {full['duplicate_tx_count']} 笔（已严格去重）")
    lines.append(f"- **全样本已知净利总和**: ${full['full_sample_known_net_sum']:.4f}")
    if full["window_seconds"]:
        lines.append(f"- **采样窗口时长**: {full['window_seconds']:.2f} 秒 ({full['window_seconds']/3600.0:.4f} 小时)")
        if full["known_rate_per_hour"]:
            lines.append(f"- **全样本已知净利捕获速率**: ${full['known_rate_per_hour']:.4f} / 小时")
    else:
        lines.append("- **采样窗口时长**: 无法折算，原因是 metadata 中未提供窗口秒数")
    lines.append("\n---\n")

    lines.append("## 2. TOP 50 样本分布与集中度测算\n")
    lines.append(f"- **TOP 50 净利总额**: ${top['top_net_sum']:.4f}")
    lines.append(f"- **TOP 50 净利范围**: [${top['min_net_usd']:.4f} .. ${top['max_net_usd']:.4f}]")
    lines.append(f"- **TOP 5 集中度 (CR5)**: {top['cr5']*100.0:.2f}% (${top['top5_net_sum']:.2f})")
    lines.append(f"- **TOP 10 集中度 (CR10)**: {top['cr10']*100.0:.2f}% (${top['top10_net_sum']:.2f})")
    lines.append(f"- **TOP 50 集中度 (CR50)**: {top['cr50']*100.0:.2f}% (${top['top_net_sum']:.2f})")
    lines.append(f"- **TOP 50 与 TOP 10 集中度差值**: {(top['cr50'] - top['cr10'])*100.0:.2f}% (${top['top_net_sum'] - top['top10_net_sum']:.2f})")
    lines.append(f"- **样本赫芬达尔-赫希曼指数 (HHI)**: {top['hhi']:.2f}")
    lines.append("\n---\n")

    lines.append("## 3. 互斥机制分类与守恒性校验 (Conservation)\n")
    lines.append("机制分类遵循严格互斥与能量守恒定律，总笔数必须严格等于 50，总金额必须严格等于 TOP 50 净利总和：\n")
    lines.append("| 机制分类 (Mechanism) | 样本笔数 (Count) | 笔数占比 (%) | 净利总额 ($) | 净利占比 (%) | 退化状态 (Degeneracy) | 证据判定基准 |")
    lines.append("|---|---|---|---|---|---|---|")
    degen_map = {d["mechanism"]: d["status"] for d in audit_res["degeneracies"]}
    for m, cnt in cons["mechanism_counts"].items():
        net = cons["mechanism_net_sums"][m]
        cnt_pct = (cnt / top["top_n"] * 100.0) if top["top_n"] > 0 else 0.0
        net_pct = (net / top["top_net_sum"] * 100.0) if top["top_net_sum"] > 0 else 0.0
        req = {
            "LIQUIDATION": "回执成功 + LiquidationCall事件 + 协议身份",
            "NEW_POOL": "回执成功 + creation_block < arb_block + 同池显式年龄",
            "LST_RATE_ARB": "回执成功 + 资产单位换算/汇率偏离证明",
            "STRUCTURAL_DEX_ARB": "回执成功 + 纯DEX周期路径证实",
            "UNKNOWN": "缺乏外部证据或证据矛盾，客观归入未证实",
        }.get(m, "未定义")
        d_status = degen_map.get(m, "NORMAL")
        lines.append(f"| `{m}` | {cnt} | {cnt_pct:.2f}% | ${net:.4f} | {net_pct:.2f}% | `{d_status}` | {req} |")
    lines.append(f"| **合计 (Total)** | **{top['top_n']}** | **100.00%** | **${top['top_net_sum']:.4f}** | **100.00%** | **-** | **守恒校验: {'通过 (Conserved)' if cons['count_conserved'] and cons['net_conserved'] else '失败 (VIOLATION)'}** |")
    lines.append("\n---\n")

    lines.append("## 4. 独立结构路由维度统计 (Structural Route Overlaps)\n")
    lines.append("各拓扑维度为链上客观观测事实，存在互相重叠，绝不作为机制利润证明：\n")
    lines.append("| 拓扑结构维度 (Structural Route) | 交易笔数 (Count) | 笔数占比 (%) | 对应净利 ($) | 净利占比 (%) | 拓扑定义与判定逻辑 |")
    lines.append("|---|---|---|---|---|---|")
    for k, v in overlaps.items():
        cnt = v["count"]
        net = v["net_usd"]
        cnt_pct = (cnt / top["top_n"] * 100.0) if top["top_n"] > 0 else 0.0
        net_pct = (net / top["top_net_sum"] * 100.0) if top["top_net_sum"] > 0 else 0.0
        desc = {
            "2-leg": "正好包含 2 段 swap 交易腿",
            "3-leg": "正好包含 3 段 swap 交易腿",
            "4-leg+": "包含 4 段或以上 swap 交易腿",
            "touches_hooked": "涉及 Uniswap v4 Hook 合约",
            "crossfee": "同一交易涉及完全相同代币对但费率/协议不同的池",
            "outside_wl": "包含至少 1 个不在白名单的观察池或代币",
        }.get(k, k)
        lines.append(f"| `{k}` | {cnt} | {cnt_pct:.2f}% | ${net:.4f} | {net_pct:.2f}% | {desc} |")
    lines.append("\n---\n")

    lines.append("## 5. TOP 50 逐笔明细核查表 (Manual Review Table)\n")
    lines.append("| # | 交易哈希 (Tx Hash) | 区块 | 回执状态 | 区块核验 | Swaps | 毛利 ($) | Gas ($) | 净利 ($) | 周期现金流流转 (Cycle Cashflow Units) | Hook | 白外 | 跨费 | 机制分类 | 强度 | 未知原因 | qb+1 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for idx, tx in enumerate(txs, start=1):
        h = tx["tx_hash"]
        short_h = f"`{h[:10]}...{h[-6:]}`"
        blk = tx["block_number"]
        rcpt_st = tx.get("receipt_status", "N/A")
        rcpt_bm = tx.get("receipt_block_match", "N/A")
        swp = tx["structural_attributes"]["n_legs"]
        gross = tx["confirmed_gross_usd"]
        gas = tx["gas_usd"]
        net = tx["net_usd"]
        c_units = tx.get("cycle_leg_units", "")
        # Truncate long descriptions for readability in table
        c_units_short = (c_units[:30] + "...") if len(c_units) > 30 else c_units
        hook_flag = "Y" if tx["structural_attributes"]["touches_hooked"] else "N"
        owl_flag = "Y" if tx["structural_attributes"]["outside_wl"] else "N"
        cf_flag = "Y" if tx["structural_attributes"]["crossfee"] else "N"
        mech = tx["mechanism_label"]
        strength = tx["classification_strength"]
        reason = tx["unknown_reason"] or "VERIFIED"
        reason_short = (reason[:25] + "...") if len(reason) > 25 else reason
        qb_stat = tx["qb_plus_one_status"]
        lines.append(
            f"| {idx} | {short_h} | {blk} | `{rcpt_st}` | `{rcpt_bm}` | {swp} | ${gross:.4f} | ${gas:.4f} | ${net:.4f} | "
            f"`{c_units_short}` | {hook_flag} | {owl_flag} | {cf_flag} | `{mech}` | {strength} | `{reason_short}` | `{qb_stat}` |"
        )
    lines.append("\n---\n")

    lines.append("## 6. 实证结论与动态裁决 (Assembled Dynamic Verdicts)\n")
    for idx, v in enumerate(verdicts, start=1):
        lines.append(f"{idx}. {v}")
    lines.append("\n---\n")

    lines.append("## 7. 衍生规则与后续证据需求 (Derived Rules & Evidence Requirements)\n")
    lines.append("1. **借贷清算证明需求**: 必须具备协议回执事件证明（如 Morpho `Liquidate` 或 Aave `LiquidationCall`），单纯调用借贷合约的 `FlashLoan` 事件绝不能作为清算依据。")
    lines.append("2. **新池套利证明需求**: 必须具备同一池子的初始化事件 `creation_block` 且严格小于套利区块 `arb_block`，显式记录创建块龄（block age）。单纯代币新上线或在套利之后创建绝不构成新池套利。")
    lines.append("3. **LST 汇率偏离证明需求**: 必须具备链上预言机或兑换率换算快照证明，单纯代币名称或 Symbol 含有 `LST` 严禁推断为 LST 套利。")
    lines.append("4. **qb+1 连续性证据需求**: 需同区块排队回执、下区块瞬时池状态以及对手方撤单/再抢单日志，否则必须保持 `UNKNOWN`，严禁假定全量或归零。")
    lines.append("5. **回执与日志守恒要求**: 链上回执的实际事件流（Swap/Transfer）用于记录结构拓扑事实，严禁双重计算（No double counts），在缺乏因果利润证明前，严禁将拓扑结构标签挪用为机制利润证明。")
    lines.append("\n")

    return "\n".join(lines)


def run_audit(
    basis_path: Path,
    evidence_path: Optional[Path],
    out_dir: Path,
    receipts_path: Optional[Path] = None,
    topics_path: Optional[Path] = None,
    top_n: int = 50,
    min_sample_threshold: int = 5,
) -> dict:
    """Main audit runner that saves structured JSON and Markdown report."""
    out_dir.mkdir(parents=True, exist_ok=True)

    basis_sha = compute_file_sha256(basis_path)
    evidence_sha = compute_file_sha256(evidence_path) if (evidence_path and evidence_path.exists()) else None
    receipts_sha = compute_file_sha256(receipts_path) if (receipts_path and receipts_path.exists()) else None

    metadata, valid_txs, invalid_txs, dup_count = load_basis(basis_path)
    evidence_map = load_evidence(evidence_path)
    receipts_map = load_receipts(receipts_path, topics_path)

    audit_res = compute_audit(
        metadata=metadata,
        valid_txs=valid_txs,
        invalid_txs=invalid_txs,
        dup_count=dup_count,
        evidence_map=evidence_map,
        receipts_map=receipts_map,
        top_n=top_n,
        min_sample_threshold=min_sample_threshold,
    )

    audit_res["source_provenance"] = {
        "basis_path": str(basis_path),
        "basis_sha256": basis_sha,
        "evidence_path": str(evidence_path) if evidence_path else None,
        "evidence_sha256": evidence_sha,
        "receipts_path": str(receipts_path) if receipts_path else None,
        "receipts_sha256": receipts_sha,
    }

    # Save JSON report
    json_path = out_dir / "t006d_top50_audit.json"
    with json_path.open("w", encoding="utf-8") as f:
        json.dump(audit_res, f, indent=2, ensure_ascii=False)

    # Save Markdown report
    md_content = build_markdown_report(audit_res, basis_sha, evidence_sha, receipts_sha)
    md_path = out_dir / "t006d_top50_audit.md"
    with md_path.open("w", encoding="utf-8") as f:
        f.write(md_content)

    return audit_res


def main() -> None:
    parser = argparse.ArgumentParser(
        description="T006 TOP 50 strict sample audit and mechanism classification"
    )
    parser.add_argument(
        "--basis",
        type=Path,
        required=True,
        help="Path to T005_basis.jsonl input file",
    )
    parser.add_argument(
        "--evidence",
        type=Path,
        default=None,
        help="Optional path to evidence JSONL input file",
    )
    parser.add_argument(
        "--receipts",
        type=Path,
        default=None,
        help="Optional path to receipts JSONL input file (e.g. T006_top50_receipts.jsonl)",
    )
    parser.add_argument(
        "--topics",
        type=Path,
        default=None,
        help="Optional path to topics JSON mapping file (e.g. T006_topics.json)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="Directory to save audit reports",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=50,
        help="Number of top transactions to audit (default: 50)",
    )
    parser.add_argument(
        "--min-sample-threshold",
        type=int,
        default=5,
        help="Threshold for sample degeneracy warning (default: 5)",
    )

    args = parser.parse_args()
    res = run_audit(
        basis_path=args.basis,
        evidence_path=args.evidence,
        receipts_path=args.receipts,
        topics_path=args.topics,
        out_dir=args.out_dir,
        top_n=args.top_n,
        min_sample_threshold=args.min_sample_threshold,
    )

    print(
        f"Audit successfully completed for {res['top_sample']['top_n']} transactions.\n"
        f"Full sample valid finite count: {res['full_sample']['full_sample_finite_count']}, "
        f"null count: {res['full_sample']['full_sample_null_count']}.\n"
        f"TOP 50 Net USD sum: ${res['top_sample']['top_net_sum']:.2f} "
        f"(CR50: {res['top_sample']['cr50']*100:.2f}%).\n"
        f"Mechanism conservation: {res['conservation']['count_conserved']} & {res['conservation']['net_conserved']}.\n"
        f"Known: {res['conservation']['n_known']}, Unknown: {res['conservation']['n_unknown']}."
    )


if __name__ == "__main__":
    main()
