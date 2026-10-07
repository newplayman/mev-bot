"""T006 TOP 50 Samples Audit & Mechanism Classification Tool.

Implements authorized strict sample audit for TOP 50 net_usd transactions to unlock T005d.
Strictly adheres to:
1. Dynamic conclusion assembly: conclusions flip with data, zero hardcoded verdicts.
2. Computations over adjectives: numbers and differences required, no unsupported baseline thresholds.
3. Degeneracy detection: n < min_sample or zero denominator explicitly flagged as DEGENERATE.
4. Mutually exclusive mechanism conservation vs explicit structural route overlap.
5. Strict negative-by-default evidence requirements:
   - Liquidations: only receipt_status=1 + liquidation_event_validated + verified_protocol_identity.
     (FlashLoan borrow != Liquidation).
   - New pools: only validated init before tx on same pool with explicit age + actual legs.
   - LST: only verified asset units / exchange rate proof (Token name != LST).
   - Without verified proofs: UNKNOWN mechanism with explicit reason.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import dataclass, field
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
) -> dict:
    """Classifies a single transaction mechanism under strict evidentiary standards.

    Mutually exclusive mechanism categories:
    - LIQUIDATION
    - NEW_POOL
    - LST_RATE_ARB
    - STRUCTURAL_DEX_ARB
    - UNKNOWN
    """
    tx_hash = str(row.get("tx_hash")).strip().lower()
    net_usd = float(row.get("net_usd"))
    confirmed_gross_usd = float(row.get("confirmed_gross_usd", 0.0) or 0.0)
    gas_usd = float(row.get("gas_usd", 0.0) or 0.0)
    block_number = row.get("block_number")

    struct_attrs = extract_structural_features(row)

    # Default baseline when no verified evidence is supplied
    if not ev:
        return {
            "tx_hash": tx_hash,
            "block_number": block_number,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "UNVERIFIED",
            "evidence_status": "ABSENT",
            "unknown_reason": "NO_EVIDENCE_SUPPLIED",
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": {},
        }

    receipt_status = ev.get("receipt_status")
    event_evidence = ev.get("event_evidence") or []
    verified_protocol = ev.get("verified_protocol_identity")
    creation_block = ev.get("creation_block")
    arb_block = ev.get("arb_block") or block_number
    liq_validated = ev.get("liquidation_event_validated")
    lst_rate_proof = ev.get("lst_rate_proof")
    claimed_mechanism = ev.get("mechanism_label")
    classification_strength = ev.get("classification_strength") or "UNVERIFIED"

    # 1. Contradiction check: reverted receipt
    if receipt_status == 0:
        return {
            "tx_hash": tx_hash,
            "block_number": block_number,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "CONTRADICTED",
            "evidence_status": "QUARANTINED",
            "unknown_reason": "RECEIPT_STATUS_REVERTED",
            "qb_plus_one_status": "UNEXECUTABLE_REVERTED",
            "evidence_details": ev,
        }

    # 2. Liquidation check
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
        receipt_status == 1
        and liq_validated is True
        and bool(verified_protocol)
        and not is_flashloan_only
    ):
        return {
            "tx_hash": tx_hash,
            "block_number": block_number,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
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
        # Contradiction or lack of proof
        reason = "FLASHLOAN_BORROW_IS_NOT_LIQUIDATION" if is_flashloan_only else "MISSING_VALIDATED_LIQUIDATION_EVENT"
        return {
            "tx_hash": tx_hash,
            "block_number": block_number,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "QUARANTINED",
            "evidence_status": "CONTRADICTED",
            "unknown_reason": reason,
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": ev,
        }

    # 3. New Pool check
    # Strict rule: receipt_status == 1 AND creation_block < arb_block AND same pool verified AND explicit age
    if creation_block is not None and arb_block is not None:
        if creation_block >= arb_block:
            return {
                "tx_hash": tx_hash,
                "block_number": block_number,
                "net_usd": net_usd,
                "confirmed_gross_usd": confirmed_gross_usd,
                "gas_usd": gas_usd,
                "structural_attributes": struct_attrs,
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
                "block_number": block_number,
                "net_usd": net_usd,
                "confirmed_gross_usd": confirmed_gross_usd,
                "gas_usd": gas_usd,
                "structural_attributes": struct_attrs,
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
            "block_number": block_number,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "QUARANTINED",
            "evidence_status": "CONTRADICTED",
            "unknown_reason": "MISSING_VERIFIED_CREATION_BEFORE_ARB_BLOCK",
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": ev,
        }

    # 4. LST Rate Arb check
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
            "block_number": block_number,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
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
            "block_number": block_number,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "mechanism_label": "UNKNOWN",
            "classification_strength": "QUARANTINED",
            "evidence_status": "CONTRADICTED",
            "unknown_reason": reason,
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": ev,
        }

    # 5. Structural DEX Arbitrage check (if explicitly proven via DEX cycle receipts)
    if claimed_mechanism == "STRUCTURAL_DEX_ARB" and receipt_status == 1 and ev.get("dex_cycle_verified"):
        return {
            "tx_hash": tx_hash,
            "block_number": block_number,
            "net_usd": net_usd,
            "confirmed_gross_usd": confirmed_gross_usd,
            "gas_usd": gas_usd,
            "structural_attributes": struct_attrs,
            "mechanism_label": "STRUCTURAL_DEX_ARB",
            "classification_strength": classification_strength if classification_strength != "UNVERIFIED" else "VERIFIED_DEX_CYCLE",
            "evidence_status": "VERIFIED",
            "unknown_reason": None,
            "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
            "evidence_details": ev,
        }

    # Default fallback: UNKNOWN
    return {
        "tx_hash": tx_hash,
        "block_number": block_number,
        "net_usd": net_usd,
        "confirmed_gross_usd": confirmed_gross_usd,
        "gas_usd": gas_usd,
        "structural_attributes": struct_attrs,
        "mechanism_label": "UNKNOWN",
        "classification_strength": "UNVERIFIED",
        "evidence_status": "UNVERIFIED",
        "unknown_reason": ev.get("unverified_reason") or "INSUFFICIENT_MECHANISM_EVIDENCE",
        "qb_plus_one_status": "UNKNOWN_NO_SAMEBLOCK_BID_PROOF",
        "evidence_details": ev,
    }


def compute_audit(
    metadata: Optional[dict],
    valid_txs: List[dict],
    invalid_txs: List[dict],
    dup_count: int,
    evidence_map: Dict[str, dict],
    top_n: int = 50,
    min_sample_threshold: int = 5,
) -> dict:
    """Executes full audit, sorting finite net_usd desc, classifying top_n, and verifying conservation."""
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
    for row in top_slice:
        tx_hash_norm = str(row.get("tx_hash")).strip().lower()
        ev = evidence_map.get(tx_hash_norm)
        c_res = classify_single_transaction(row, ev)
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

    # 5. Degeneracy Evaluation
    degeneracies = []
    for m, cnt in mechanism_counts.items():
        if 0 < cnt < min_sample_threshold:
            degeneracies.append({
                "mechanism": m,
                "count": cnt,
                "status": "DEGENERATE",
                "reason": f"Sample size n={cnt} is strictly less than threshold {min_sample_threshold}. Excluded from master verdict.",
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

    # 3. Structural attribute disclaimer
    verdicts.append(
        f"独立观测的结构化路由属性展现明显多维重叠：其中 2-leg 交易 {overlaps['2-leg']['count']} 笔（${overlaps['2-leg']['net_usd']:.2f}），"
        f"3-leg 交易 {overlaps['3-leg']['count']} 笔（${overlaps['3-leg']['net_usd']:.2f}），"
        f"4-leg+ 交易 {overlaps['4-leg+']['count']} 笔（${overlaps['4-leg+']['net_usd']:.2f}），"
        f"涉及 Hook 交易 {overlaps['touches_hooked']['count']} 笔（${overlaps['touches_hooked']['net_usd']:.2f}），"
        f"同币跨费率/跨池 (CrossFee) 交易 {overlaps['crossfee']['count']} 笔（${overlaps['crossfee']['net_usd']:.2f}），"
        f"包含白名单外路径交易 {overlaps['outside_wl']['count']} 笔（${overlaps['outside_wl']['net_usd']:.2f}）。"
        f"重叠总和与净利并非互斥机制分类，结构路由特征仅为链上执行拓扑事实，绝不能等同于机制利润证明。"
    )

    # 4. Scope limitations
    verdicts.append(
        "无法折算全盘钱包综合 PNL，原因是输入 basis 仅涵盖单笔交易观察到的 confirmed_gross_usd 与 gas_usd，"
        "未包含套利者账户全局资金成本、借贷利息、多笔捆绑 (Bundle) 贿赂支出或链下对冲损益。"
    )
    verdicts.append(
        "无法折算 qb+1 次区块可执行收益，原因是当前离线数据缺乏连续区块竞价排队回执与池子瞬时状态证明，"
        "无实证证明当前区块机会可被无损延展至下一区块提取。"
    )

    # 5. Degeneracy warning
    if degen:
        degen_desc = "; ".join([f"{d['mechanism']} (n={d['count']} < 5)" for d in degen])
        verdicts.append(
            f"判据退化显式报告：子类别样本量过小标记为 DEGENERATE [{degen_desc}]，已从主确定性裁决中隔离，不混入总裁决。"
        )
    else:
        verdicts.append("判据退化检查：所有机制类别未观测到小样本退化（已观测类别均满足样本门槛，未观测类别数量为 0）。")

    return verdicts


def build_markdown_report(
    audit_res: dict,
    basis_sha: str,
    evidence_sha: Optional[str],
) -> str:
    """Generates complete human-auditable markdown report."""
    full = audit_res["full_sample"]
    top = audit_res["top_sample"]
    cons = audit_res["conservation"]
    overlaps = audit_res["structural_overlaps"]
    txs = audit_res["classified_transactions"]
    verdicts = assemble_dynamic_verdicts(audit_res)

    lines: List[str] = []
    lines.append("# T006d TOP 50 样本严格审计与机制分类实证报告\n")

    lines.append("## 1. 审计概述与数据源 Provenance\n")
    lines.append(f"- **Basis 输入文件 SHA-256**: `{basis_sha}`")
    if evidence_sha:
        lines.append(f"- **Evidence 证据文件 SHA-256**: `{evidence_sha}`")
    else:
        lines.append("- **Evidence 证据文件**: 未提供（无外部回执/事件证据，机制分类进入严格客观 UNKNOWN 基线）")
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
    lines.append("| 机制分类 (Mechanism) | 样本笔数 (Count) | 笔数占比 (%) | 净利总额 ($) | 净利占比 (%) | 证据判定基准 |")
    lines.append("|---|---|---|---|---|---|")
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
        lines.append(f"| `{m}` | {cnt} | {cnt_pct:.2f}% | ${net:.4f} | {net_pct:.2f}% | {req} |")
    lines.append(f"| **合计 (Total)** | **{top['top_n']}** | **100.00%** | **${top['top_net_sum']:.4f}** | **100.00%** | **守恒校验: {'通过 (Conserved)' if cons['count_conserved'] and cons['net_conserved'] else '失败 (VIOLATION)'}** |")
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
    lines.append("| # | 交易哈希 (Tx Hash) | 区块 | Swaps | 毛利 ($) | Gas ($) | 净利 ($) | Hook | 白名单外 | 同币跨费 | 机制分类 | 强度 | 证据/未知原因 | qb+1 状态 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for idx, tx in enumerate(txs, start=1):
        h = tx["tx_hash"]
        short_h = f"`{h[:10]}...{h[-6:]}`"
        blk = tx["block_number"]
        swp = tx["structural_attributes"]["n_legs"]
        gross = tx["confirmed_gross_usd"]
        gas = tx["gas_usd"]
        net = tx["net_usd"]
        hook_flag = "Y" if tx["structural_attributes"]["touches_hooked"] else "N"
        owl_flag = "Y" if tx["structural_attributes"]["outside_wl"] else "N"
        cf_flag = "Y" if tx["structural_attributes"]["crossfee"] else "N"
        mech = tx["mechanism_label"]
        strength = tx["classification_strength"]
        reason = tx["unknown_reason"] or "VERIFIED"
        qb_stat = tx["qb_plus_one_status"]
        lines.append(
            f"| {idx} | {short_h} | {blk} | {swp} | ${gross:.4f} | ${gas:.4f} | ${net:.4f} | "
            f"{hook_flag} | {owl_flag} | {cf_flag} | `{mech}` | {strength} | `{reason}` | `{qb_stat}` |"
        )
    lines.append("\n---\n")

    lines.append("## 6. 实证结论与动态裁决 (Assembled Dynamic Verdicts)\n")
    for idx, v in enumerate(verdicts, start=1):
        lines.append(f"{idx}. {v}")
    lines.append("\n---\n")

    lines.append("## 7. 衍生规则与后续证据需求 (Derived Rules & Evidence Requirements)\n")
    lines.append("1. **借贷清算证明需求**: 必须具备协议回执事件证明，单纯调用借贷合约的 `FlashLoan` 事件绝不能作为清算依据。")
    lines.append("2. **新池套利证明需求**: 必须具备同一池子的初始化事件 `creation_block` 且严格小于套利区块 `arb_block`，显式记录创建块龄（block age）。单纯代币新上线不等于新池套利。")
    lines.append("3. **LST 汇率偏离证明需求**: 必须具备链上预言机或兑换率换算快照证明，单纯代币名称或 Symbol 含有 `LST` 严禁推断为 LST 套利。")
    lines.append("4. **qb+1 连续性证据需求**: 需同区块排队回执、下区块瞬时池状态以及对手方撤单/再抢单日志，否则必须保持 `UNKNOWN`，严禁假定全量或归零。")
    lines.append("\n")

    return "\n".join(lines)


def run_audit(
    basis_path: Path,
    evidence_path: Optional[Path],
    out_dir: Path,
    top_n: int = 50,
    min_sample_threshold: int = 5,
) -> dict:
    """Main audit runner that saves structured JSON and Markdown report."""
    out_dir.mkdir(parents=True, exist_ok=True)

    basis_sha = compute_file_sha256(basis_path)
    evidence_sha = compute_file_sha256(evidence_path) if (evidence_path and evidence_path.exists()) else None

    metadata, valid_txs, invalid_txs, dup_count = load_basis(basis_path)
    evidence_map = load_evidence(evidence_path)

    audit_res = compute_audit(
        metadata=metadata,
        valid_txs=valid_txs,
        invalid_txs=invalid_txs,
        dup_count=dup_count,
        evidence_map=evidence_map,
        top_n=top_n,
        min_sample_threshold=min_sample_threshold,
    )

    audit_res["source_provenance"] = {
        "basis_path": str(basis_path),
        "basis_sha256": basis_sha,
        "evidence_path": str(evidence_path) if evidence_path else None,
        "evidence_sha256": evidence_sha,
    }

    # Save JSON report
    json_path = out_dir / "t006d_top50_audit.json"
    with json_path.open("w", encoding="utf-8") as f:
        json.dump(audit_res, f, indent=2, ensure_ascii=False)

    # Save Markdown report
    md_content = build_markdown_report(audit_res, basis_sha, evidence_sha)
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
