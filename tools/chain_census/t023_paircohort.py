#!/usr/bin/env python3
"""
tools/chain_census/t023_paircohort.py

Cohort conditioning of measured 821 adjacent shared-pool pairs versus four high-revert senders.
Offline only, no network/RPC/subprocess.

Rules:
  1. No hardcoded conclusion sentences; all verdicts assembled from variable expressions.
     Explicit negative findings accepted and reported without whitewashing.
  2. No adjectives replacing calculations. Values and deltas explicitly specified.
  3. Degeneracy reporting on near-zero denominators or small sample size (n < 30).
     DEGENERATE tiers explicitly excluded from primary verdicts.
  4. Descriptive adjacent-cohort rates, not probability of profit or strategy replication EV.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


SWAP_TOPICS = {
    "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",  # Uniswap V2 Swap
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",  # Uniswap V3 Swap
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",  # Curve TokenExchange
    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",  # Curve TokenExchangeUnderlying
}

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

SMALL_SAMPLE_THRESHOLD = 30


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def load_boundaries(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    return []


def is_in_common_segments(mono_ns: Optional[int], boundaries: List[Dict[str, Any]]) -> bool:
    if type(mono_ns) is not int:
        return False
    if not boundaries:
        # If boundaries not supplied or empty, cannot prove common segments
        return False
    for b in boundaries:
        start = b.get("ready_mono_ns")
        end = b.get("common_observed_end_mono_ns")
        if start is not None and end is not None:
            if start <= mono_ns <= end:
                return True
    return False


def load_pairs_data(
    pairs_path: Path,
    boundaries: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Step 1: Reconcile measured 821 adjacent shared-pool pairs.
    Exact criteria:
      - scope == "full_whitelist"
      - overlap_required is True
      - mode == "immediate_next_transaction"
      - in common segments (within window boundaries mono_ns)
      - dedup by (block, trigger_hash, candidate_hash)
    """
    total_raw = 0
    scope_rejected = 0
    overlap_rejected = 0
    mode_rejected = 0
    window_rejected = 0
    duplicate_rejected = 0

    seen_keys: Set[Tuple[int, str, str]] = set()
    accepted_pairs: List[Dict[str, Any]] = []

    if not pairs_path.exists():
        return {
            "error": f"FILE_NOT_FOUND: {pairs_path}",
            "accepted_pairs": [],
            "reconciliation": {
                "total_raw": 0,
                "accepted_count": 0,
                "expected_target": 821,
                "delta": -821,
                "reconciled": False,
                "status": "MISSING_INPUT_FILE",
            },
        }

    with open(pairs_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            total_raw += 1
            record = json.loads(line)

            # Check scope
            if record.get("scope") != "full_whitelist":
                scope_rejected += 1
                continue

            # Check overlap_required
            if record.get("overlap_required") is not True:
                overlap_rejected += 1
                continue

            # Check mode
            if record.get("mode") != "immediate_next_transaction":
                mode_rejected += 1
                continue

            # Both endpoints must lie in the SAME measured capture segment.
            c_feed = record.get("candidate_feed") or {}
            t_feed = record.get("trigger_feed") or {}
            cm, tm = c_feed.get("mono_ns"), t_feed.get("mono_ns")
            if not (type(cm) is int and type(tm) is int and any(
                b["ready_mono_ns"] <= cm <= b["common_observed_end_mono_ns"]
                and b["ready_mono_ns"] <= tm <= b["common_observed_end_mono_ns"]
                for b in boundaries
                if type(b.get("ready_mono_ns")) is int and type(b.get("common_observed_end_mono_ns")) is int
            )):
                window_rejected += 1
                continue

            # Dedup key: (block, trigger_hash, candidate_hash)
            block = record.get("block", 0)
            trigger_h = (record.get("trigger_hash") or "").lower()
            candidate_h = (record.get("candidate_hash") or "").lower()
            key = (block, trigger_h, candidate_h)

            if key in seen_keys:
                duplicate_rejected += 1
                continue

            seen_keys.add(key)
            accepted_pairs.append(record)

    accepted_count = len(accepted_pairs)
    expected_target = 821
    delta = accepted_count - expected_target
    reconciled = (delta == 0)

    verdict = (
        "EXACT_RECONCILED"
        if reconciled
        else f"DISCREPANCY_DELTA_{delta:+d}"
    )

    reconciliation = {
        "total_raw": total_raw,
        "scope_rejected": scope_rejected,
        "overlap_rejected": overlap_rejected,
        "mode_rejected": mode_rejected,
        "window_rejected": window_rejected,
        "duplicate_rejected": duplicate_rejected,
        "accepted_count": accepted_count,
        "expected_target": expected_target,
        "delta": delta,
        "reconciled": reconciled,
        "status": verdict,
    }

    return {
        "accepted_pairs": accepted_pairs,
        "reconciliation": reconciliation,
    }


def load_receipts_from_sources(
    pairs_receipts_path: Optional[Path],
    additional_receipt_paths: List[Path],
) -> Dict[str, Dict[str, Any]]:
    """
    Load receipts mapping tx_hash (lowercase) -> receipt dict.
    """
    receipts: Dict[str, Dict[str, Any]] = {}
    all_paths = []
    if pairs_receipts_path and pairs_receipts_path.exists():
        all_paths.append(pairs_receipts_path)
    for p in additional_receipt_paths:
        if p.exists():
            all_paths.append(p)

    for p in all_paths:
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                data = json.loads(line)
                tx_hash = data.get("tx_hash")
                rec = data.get("receipt")
                err = data.get("error")
                if tx_hash and rec and not err:
                    receipts[tx_hash.lower()] = rec

    return receipts


def load_funding_relations(funding_path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if funding_path and funding_path.exists():
        with open(funding_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def run_cohort_analysis(
    pairs_path: Path,
    spray_accounting_path: Path,
    pairs_receipts_path: Optional[Path],
    heads_signed_path: Optional[Path],
    boundaries_path: Path,
    funding_relations_path: Optional[Path],
    additional_receipt_paths: List[Path],
) -> Dict[str, Any]:
    # 1. Load boundaries
    boundaries = load_boundaries(boundaries_path)

    # 2. Reconcile 821 pairs
    pairs_loaded = load_pairs_data(pairs_path, boundaries)
    accepted_pairs = pairs_loaded["accepted_pairs"]
    reconciliation = pairs_loaded["reconciliation"]

    # 3. Load spray accounting
    if not spray_accounting_path.exists():
        return {
            "error": f"FILE_NOT_FOUND: {spray_accounting_path}",
            "reconciliation": reconciliation,
        }

    with open(spray_accounting_path, "r", encoding="utf-8") as f:
        spray_data = json.load(f)

    # Extract Top 4 by revert EOAs
    top10_by_revert = spray_data.get("top10_by_revert", [])
    top4_by_revert = top10_by_revert[:4]
    if len(top4_by_revert) < 4:
        top4_list_status = f"INCOMPLETE_TOP4_COUNT_{len(top4_by_revert)}"
    else:
        top4_list_status = "FOUR_EOAS_LOADED"

    top4_dict: Dict[str, Dict[str, Any]] = {}
    for entry in top4_by_revert:
        addr = entry.get("from", "").lower()
        if addr:
            top4_dict[addr] = entry

    # Extract strict cash subset tx hashes
    strict_cash_subset = spray_data.get("strict_plain_cash_subset", [])
    strict_cash_hashes = {
        item.get("tx_hash", "").lower()
        for item in strict_cash_subset
        if item.get("tx_hash")
    }

    # 4. Load receipts
    receipts = load_receipts_from_sources(pairs_receipts_path, additional_receipt_paths)

    # 5. Load funding relations if available
    funding_data = load_funding_relations(funding_relations_path)
    shared_funder_pairs_set: Set[Tuple[str, str]] = set()
    if funding_data:
        for match in funding_data.get("matching_pair_details", []):
            t_h = (match.get("trigger_hash") or "").lower()
            c_h = (match.get("candidate_hash") or "").lower()
            if match.get("prior_common_funders"):
                shared_funder_pairs_set.add((t_h, c_h))

    # 6. Analyze accepted pairs
    total_accepted_pairs = len(accepted_pairs)

    # Per-EOA tracking
    per_eoa_cohort: Dict[str, Dict[str, Any]] = {}
    for addr, base_info in top4_dict.items():
        per_eoa_cohort[addr] = {
            "from": addr,
            "target_contract": base_info.get("to", "").lower(),
            "all_attempts_n": base_info.get("n", 0),
            "all_attempts_revert_n": base_info.get("revert", 0),
            "all_attempts_status1_n": base_info.get("status1", 0),
            "all_attempts_revert_rate": (
                base_info.get("revert", 0) / base_info.get("n")
                if base_info.get("n", 0) > 0
                else 0.0
            ),
            "all_attempts_strict_plain_n": base_info.get("strict_plain_n", 0),
            # In cohort (821 pairs) counters
            "cohort_candidate_matched_n": 0,
            "cohort_candidate_status0_revert_n": 0,
            "cohort_candidate_status1_with_swap_n": 0,
            "cohort_candidate_status1_no_swap_n": 0,
            "cohort_candidate_status_other_n": 0,
            "cohort_candidate_strict_cash_n": 0,
            "cohort_matched_hashes": [],
        }

    # Aggregate pair relations
    same_from_pairs_count = 0
    same_to_pairs_count = 0
    missing_candidate_receipt_count = 0
    missing_trigger_receipt_count = 0
    same_from_examples: List[Dict[str, Any]] = []

    matched_cohort_pairs: List[Dict[str, Any]] = []

    for pair in accepted_pairs:
        t_hash = (pair.get("trigger_hash") or "").lower()
        c_hash = (pair.get("candidate_hash") or "").lower()
        block_num = pair.get("block", 0)

        t_rec = receipts.get(t_hash)
        c_rec = receipts.get(c_hash)

        if not t_rec:
            missing_trigger_receipt_count += 1
        if not c_rec:
            missing_candidate_receipt_count += 1
            continue

        c_from = (c_rec.get("from") or "").lower()
        c_to = (c_rec.get("to") or "").lower()
        t_from = (t_rec.get("from") or "").lower() if t_rec else None
        t_to = (t_rec.get("to") or "").lower() if t_rec else None

        # Check same_from
        if t_from and c_from and t_from == c_from:
            same_from_pairs_count += 1
            if len(same_from_examples) < 5:
                same_from_examples.append({
                    "block": block_num,
                    "from": c_from,
                    "trigger_hash": t_hash,
                    "candidate_hash": c_hash,
                })

        # Check same_to
        if t_to and c_to and t_to == c_to:
            same_to_pairs_count += 1

        # Check candidate status
        raw_status = c_rec.get("status")
        status_int = int(raw_status, 16) if raw_status in ("0x0", "0x1") else raw_status if type(raw_status) is int and raw_status in (0, 1) else None

        # Check standard Swap logs
        topics = [
            z["topics"][0].lower()
            for z in c_rec.get("logs", [])
            if z.get("topics")
        ]
        has_swap = any(t in SWAP_TOPICS for t in topics)

        # Check genuine strict cash subset
        in_strict_cash = (c_hash in strict_cash_hashes)

        # Match candidate against Top 4 EOAs
        if c_from in per_eoa_cohort:
            eoa_stats = per_eoa_cohort[c_from]
            eoa_stats["cohort_candidate_matched_n"] += 1
            eoa_stats["cohort_matched_hashes"].append(c_hash)

            if status_int == 0:
                eoa_stats["cohort_candidate_status0_revert_n"] += 1
            elif status_int == 1:
                if has_swap:
                    eoa_stats["cohort_candidate_status1_with_swap_n"] += 1
                else:
                    eoa_stats["cohort_candidate_status1_no_swap_n"] += 1
            else:
                eoa_stats["cohort_candidate_status_other_n"] += 1

            if in_strict_cash:
                eoa_stats["cohort_candidate_strict_cash_n"] += 1

            matched_cohort_pairs.append({
                "block": block_num,
                "trigger_hash": t_hash,
                "candidate_hash": c_hash,
                "candidate_from": c_from,
                "candidate_to": c_to,
                "status": status_int,
                "has_swap": has_swap,
                "in_strict_cash": in_strict_cash,
                "shared_pool_match": True,
            })

    # Calculate rates, denominators, and degeneracy status per EOA
    per_eoa_evaluations: List[Dict[str, Any]] = []
    total_matched_top4 = sum(x["cohort_candidate_matched_n"] for x in per_eoa_cohort.values())
    sum_all_attempts_top4 = sum(x["all_attempts_n"] for x in per_eoa_cohort.values())

    for addr, eoa_stats in per_eoa_cohort.items():
        matched_n = eoa_stats["cohort_candidate_matched_n"]
        all_attempts_n = eoa_stats["all_attempts_n"]

        # Denominator A: Cohort denominator (821 or total accepted)
        cohort_denom = total_accepted_pairs
        cohort_share = (matched_n / cohort_denom) if cohort_denom > 0 else 0.0

        # Denominator B: EOA All attempts denominator
        capture_rate = (matched_n / all_attempts_n) if all_attempts_n > 0 else 0.0

        # Subsets ratios in cohort candidate matches
        status0_ratio = (eoa_stats["cohort_candidate_status0_revert_n"] / matched_n) if matched_n > 0 else 0.0
        status1_swap_ratio = (eoa_stats["cohort_candidate_status1_with_swap_n"] / matched_n) if matched_n > 0 else 0.0
        strict_cash_ratio = (eoa_stats["cohort_candidate_strict_cash_n"] / matched_n) if matched_n > 0 else 0.0

        # Degeneracy classification
        if all_attempts_n == 0:
            degeneracy = "DEGENERATE_ZERO_ATTEMPTS"
            usable_for_primary_verdict = False
            reason = "EOA has 0 all-attempts recorded in window."
        elif matched_n == 0:
            degeneracy = "DEGENERATE_ZERO_COHORT_MATCHES"
            usable_for_primary_verdict = False
            reason = f"0 candidate matches found in 821 cohort pairs (n=0)."
        elif matched_n < SMALL_SAMPLE_THRESHOLD:
            degeneracy = f"DEGENERATE_SMALL_SAMPLE_N_{matched_n}"
            usable_for_primary_verdict = False
            reason = (
                f"Candidate matches n={matched_n} is below minimum statistical threshold "
                f"of {SMALL_SAMPLE_THRESHOLD}."
            )
        else:
            degeneracy = "NON_DEGENERATE_SUFFICIENT_N"
            usable_for_primary_verdict = True
            reason = f"Candidate matches n={matched_n} >= {SMALL_SAMPLE_THRESHOLD}."

        eoa_eval = {
            "from": addr,
            "target_contract": eoa_stats["target_contract"],
            "denominators": {
                "cohort_denominator": cohort_denom,
                "all_attempts_denominator": all_attempts_n,
                "denominators_distinct": True,
            },
            "counts": {
                "cohort_candidate_matched_n": matched_n,
                "all_attempts_n": all_attempts_n,
                "all_attempts_revert_n": eoa_stats["all_attempts_revert_n"],
                "all_attempts_status1_n": eoa_stats["all_attempts_status1_n"],
                "cohort_candidate_status0_revert_n": eoa_stats["cohort_candidate_status0_revert_n"],
                "cohort_candidate_status1_with_swap_n": eoa_stats["cohort_candidate_status1_with_swap_n"],
                "cohort_candidate_status1_no_swap_n": eoa_stats["cohort_candidate_status1_no_swap_n"],
                "cohort_candidate_strict_cash_n": eoa_stats["cohort_candidate_strict_cash_n"],
            },
            "rates": {
                "cohort_share_rate": cohort_share,
                "all_attempts_capture_rate": capture_rate,
                "in_cohort_status0_revert_rate": status0_ratio,
                "in_cohort_status1_with_swap_rate": status1_swap_ratio,
                "in_cohort_strict_cash_rate": strict_cash_ratio,
                "all_attempts_revert_rate": eoa_stats["all_attempts_revert_rate"],
            },
            "degeneracy": {
                "status": degeneracy,
                "usable_for_primary_verdict": usable_for_primary_verdict,
                "threshold": SMALL_SAMPLE_THRESHOLD,
                "reason": reason,
            },
        }
        per_eoa_evaluations.append(eoa_eval)

    # Trigger relations assessment
    shared_funder_count = len(shared_funder_pairs_set) if funding_data else "UNKNOWN_NO_FUNDING_SOURCE"

    trigger_relations = {
        "same_from_pairs_count": same_from_pairs_count,
        "same_to_pairs_count": same_to_pairs_count,
        "shared_funder_pairs_count": shared_funder_count,
        "same_controller": "UNKNOWN",
        "causal_trigger": "UNKNOWN",
        "blind": "UNKNOWN",
        "private_channel": "UNKNOWN",
        "epistemological_rationale": {
            "same_controller": (
                "Different or identical 'from'/'to' addresses cannot prove or disprove "
                "common control. Off-chain bot controller identity is unobservable on-chain."
            ),
            "causal_trigger": (
                "Chronological block adjacency in a shared pool is a necessary condition "
                "for backrunning but does not prove causal triggering."
            ),
            "blind": (
                "High revert rates in spray attempts do not prove blind spraying without "
                "observing local off-chain state evaluation or mempool feeds."
            ),
            "private_channel": (
                "Same-block and same-feed arrival is a property of the public Sequencer Feed "
                "broadcast architecture and does not prove private peering or priority channel."
            ),
        },
    }

    # Assembled verdicts (no hardcoded sentences, assembled from variable expressions)
    # Check whether any EOA is non-degenerate
    usable_eoas = [e for e in per_eoa_evaluations if e["degeneracy"]["usable_for_primary_verdict"]]
    overall_degeneracy = (
        "ALL_EOAS_DEGENERATE_SMALL_SAMPLE"
        if not usable_eoas
        else f"PARTIAL_DEGENERATE_{len(per_eoa_evaluations)-len(usable_eoas)}_OF_{len(per_eoa_evaluations)}"
    )

    cohort_top4_share = (total_matched_top4 / total_accepted_pairs) if total_accepted_pairs > 0 else 0.0
    attempts_top4_capture = (total_matched_top4 / sum_all_attempts_top4) if sum_all_attempts_top4 > 0 else 0.0

    assembled_verdict_sentences = [
        (
            f"RECONCILIATION: {reconciliation['status']}; accepted {reconciliation['accepted_count']} "
            f"of target {reconciliation['expected_target']} pairs (delta={reconciliation['delta']})."
        ),
        (
            f"COHORT_CAPTURE: Top 4 high-revert EOAs account for {total_matched_top4} of "
            f"{total_accepted_pairs} adjacent shared-pool candidate pairs "
            f"(cohort_share={cohort_top4_share*100:.4f}%). "
            f"Non-Top-4 candidates account for {total_accepted_pairs - total_matched_top4} "
            f"pairs ({(1 - cohort_top4_share)*100:.4f}%)."
        ),
        (
            f"SPRAY_ATTEMPTS_DISTINCTION: Out of {sum_all_attempts_top4} total spray attempts by "
            f"the Top 4 EOAs in the window, only {total_matched_top4} appear as candidate in the "
            f"821 cohort pairs (capture_rate={attempts_top4_capture*100:.4f}%, "
            f"unmatched_attempts={sum_all_attempts_top4 - total_matched_top4})."
        ),
        (
            f"DEGENERACY_AND_SAMPLE_SIZE: {overall_degeneracy}; {len(usable_eoas)} of "
            f"{len(per_eoa_evaluations)} EOAs have n >= {SMALL_SAMPLE_THRESHOLD}. "
            f"Per-EOA matched counts: {[e['counts']['cohort_candidate_matched_n'] for e in per_eoa_evaluations]}."
        ),
        (
            f"CANDIDATE_OUTCOMES_IN_MATCHES: Among the {total_matched_top4} matched candidates, "
            f"status0_reverts={sum(e['counts']['cohort_candidate_status0_revert_n'] for e in per_eoa_evaluations)}, "
            f"status1_with_swap={sum(e['counts']['cohort_candidate_status1_with_swap_n'] for e in per_eoa_evaluations)}, "
            f"strict_cash_subset={sum(e['counts']['cohort_candidate_strict_cash_n'] for e in per_eoa_evaluations)}."
        ),
        (
            f"UNOBSERVABLES_VERDICT: same_controller={trigger_relations['same_controller']}, "
            f"causal_trigger={trigger_relations['causal_trigger']}, "
            f"blind={trigger_relations['blind']}, "
            f"private_channel={trigger_relations['private_channel']}."
        ),
        (
            "SCOPE_DECLARATION: Descriptive adjacent-cohort conditioning only; "
            "cannot be converted into probability of profit or strategy replication EV "
            "(reason: unobserved off-chain latency, private gas auctions, and incomplete token valuation)."
        ),
    ]

    result = {
        "reconciliation": reconciliation,
        "input_artifacts": {
            "pairs_path": str(pairs_path),
            "spray_accounting_path": str(spray_accounting_path),
            "pairs_receipts_path": str(pairs_receipts_path) if pairs_receipts_path else None,
            "boundaries_path": str(boundaries_path),
            "funding_relations_path": str(funding_relations_path) if funding_relations_path else None,
        },
        "top4_eoa_conditioning": {
            "top4_status": top4_list_status,
            "denominators_summary": {
                "cohort_denominator_total": total_accepted_pairs,
                "top4_all_attempts_sum": sum_all_attempts_top4,
                "top4_cohort_matched_total": total_matched_top4,
                "top4_cohort_share_rate": cohort_top4_share,
                "top4_attempts_capture_rate": attempts_top4_capture,
            },
            "per_eoa_evaluations": per_eoa_evaluations,
            "matched_cohort_pairs_sample": matched_cohort_pairs[:10],
        },
        "trigger_candidate_relations": trigger_relations,
        "missing_receipts": {
            "trigger": missing_trigger_receipt_count,
            "candidate": missing_candidate_receipt_count,
        },
        "overall_degeneracy": overall_degeneracy,
        "assembled_verdict_sentences": assembled_verdict_sentences,
    }

    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Condition 821 adjacent pairs versus top 4 high-revert senders."
    )
    parser.add_argument(
        "--pairs",
        type=Path,
        default=Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/pairs.jsonl"),
        help="Path to pairs.jsonl",
    )
    parser.add_argument(
        "--spray-accounting",
        type=Path,
        default=Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json"),
        help="Path to actual_spray_accounting.json",
    )
    parser.add_argument(
        "--pairs-receipts",
        type=Path,
        default=Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/pairs_receipts.jsonl"),
        help="Path to pairs_receipts.jsonl",
    )
    parser.add_argument(
        "--heads-signed",
        type=Path,
        default=Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/heads_signed.jsonl"),
        help="Path to heads_signed.jsonl",
    )
    parser.add_argument(
        "--funding-relations",
        type=Path,
        default=Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/funding_relations.json"),
        help="Path to funding_relations.json",
    )
    parser.add_argument(
        "--boundaries",
        type=Path,
        default=Path("../mev-bot-artifacts/ops/t2/feed/T002-logs/segmented-window-boundaries.json"),
        help="Path to segmented-window-boundaries.json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T023_paircohort"
        ),
        help="Output directory for results",
    )
    args = parser.parse_args()

    # Discover additional receipt files if present in the same directory as pairs_receipts
    additional_receipt_paths = []
    if args.pairs_receipts and args.pairs_receipts.parent.exists():
        base_dir = args.pairs_receipts.parent
        for i in range(9):
            h_p = base_dir / f"heads_{i}.jsonl"
            if h_p.exists():
                additional_receipt_paths.append(h_p)
        for r_p in sorted(base_dir.glob("remaining_*.jsonl")):
            additional_receipt_paths.append(r_p)

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    result = run_cohort_analysis(
        pairs_path=args.pairs,
        spray_accounting_path=args.spray_accounting,
        pairs_receipts_path=args.pairs_receipts,
        heads_signed_path=args.heads_signed,
        boundaries_path=args.boundaries,
        funding_relations_path=args.funding_relations,
        additional_receipt_paths=additional_receipt_paths,
    )

    out_json = out_dir / "t023_paircohort_analysis.json"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    print(f"Cohort conditioning completed.")
    print(f"Output written to: {out_json}")
    print(f"Reconciliation: {result['reconciliation']['status']} (accepted: {result['reconciliation']['accepted_count']}, delta: {result['reconciliation']['delta']})")
    print(f"Overall Degeneracy: {result['overall_degeneracy']}")
    print(f"Assembled Verdicts:")
    for v in result["assembled_verdict_sentences"]:
        print(f"  - {v}")


if __name__ == "__main__":
    main()
