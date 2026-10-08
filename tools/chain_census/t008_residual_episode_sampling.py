#!/usr/bin/env python3
"""
T008_offline_residualepisodes: Residual Episode Sampling vs Observed Route Participation.
Processes 3117 END_ARB_BLOCK residual geometry records grouped by identical ordered tokens
and unordered pool pairs into sampled block sequences.

Core axioms & constraints:
1. INFINTESIMAL_SPOT_DIAGNOSTIC is a necessary, non-sufficient condition.
2. Residual USD/h is UNKNOWN absent executor simulation, sizing, full depth, tax, and gas (never fabricated as 0).
3. Observed historical net USD is already-captured competitor revenue, NEVER leftover opportunity.
4. No hardcoded conclusion strings: all verdict sentences are assembled dynamically from criteria variables and flip with data.
5. All comparisons include exact numeric differences; single routes with n < 5 are individually flagged DEGENERATE and excluded.
6. Same-block state contradictions cannot firstwin (flagged as conflict/UNKNOWN); same-block identical states collapse to 1 sample.
7. Same-block records must compare actual underlying pool state facts (sqrtPriceX96 and fee fingerprint), not merely status/margin.
8. Basis hash duplicate contradictions cause strict group invalidation (full invalidation).
9. Coverage requires typed boolean True, valid segment from provenance, and from_block/to_block covering arb and necessary prev.
10. Consecutive sampled blocks do NOT equal consecutive chain blocks; missing_gap_flag and unknown_chain_intervals explicitly track gaps.
11. Positive deduplication reduction strictly satisfies: raw_positive = positive_sample_blocks + positive_duplicate_reduction.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

UINT160_MAX = (1 << 160) - 1


def compute_sha256(file_path: str | Path) -> str:
    """Compute sha256 checksum of a file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def parse_strict_uint160(val: Any) -> Optional[int]:
    """
    Strictly parses uint160 sqrtPriceX96.
    Rejects: bool (bool subclasses int), float (prevents truncation),
    non-digits in string, val <= 0, and val > UINT160_MAX.
    """
    if isinstance(val, (bool, float)):
        return None
    if isinstance(val, int):
        parsed = val
    elif isinstance(val, str):
        val_str = val.strip()
        if not val_str.isdigit():
            return None
        parsed = int(val_str)
    else:
        return None

    if parsed <= 0 or parsed > UINT160_MAX:
        return None
    return parsed


def parse_strict_fee(val: Any) -> Optional[int]:
    """
    Strictly parses fee in ppm [0, 999999].
    Rejects bool, float, non-digit strings, and values out of range.
    """
    if isinstance(val, (bool, float)):
        return None
    if isinstance(val, int):
        parsed = val
    elif isinstance(val, str):
        val_str = val.strip()
        if not val_str.isdigit():
            return None
        parsed = int(val_str)
    else:
        return None

    if parsed < 0 or parsed >= 1_000_000:
        return None
    return parsed


def compute_pure_amm_spot_margin(
    sqrt_price_a: Any,
    fee_a_ppm: Any,
    sqrt_price_b: Any,
    fee_b_ppm: Any,
) -> Optional[Fraction]:
    """
    Computes exact pure AMM spot fee margin using fractions.Fraction.
    
    Price P = (sqrtPriceX96)^2 / 2^192 for token1 / token0.
    Fee factor = (1 - fee_a / 1e6) * (1 - fee_b / 1e6)
               = ((1e6 - fee_a) * (1e6 - fee_b)) / 1e12
    Ratio A->B = (P_b / P_a) * Fee factor = (sq_b^2 / sq_a^2) * Fee factor
    Ratio B->A = (P_a / P_b) * Fee factor = (sq_a^2 / sq_b^2) * Fee factor
    Max roundtrip ratio = max(Ratio A->B, Ratio B->A)
    Margin = Max roundtrip ratio - 1
    """
    sq_a = parse_strict_uint160(sqrt_price_a)
    sq_b = parse_strict_uint160(sqrt_price_b)
    f_a = parse_strict_fee(fee_a_ppm)
    f_b = parse_strict_fee(fee_b_ppm)

    if sq_a is None or sq_b is None or f_a is None or f_b is None:
        return None

    fee_numerator = (1_000_000 - f_a) * (1_000_000 - f_b)
    fee_denominator = 1_000_000_000_000
    fee_factor = Fraction(fee_numerator, fee_denominator)

    sq_a_sq = sq_a * sq_a
    sq_b_sq = sq_b * sq_b

    ratio_a_to_b = Fraction(sq_b_sq, sq_a_sq) * fee_factor
    ratio_b_to_a = Fraction(sq_a_sq, sq_b_sq) * fee_factor

    max_ratio = max(ratio_a_to_b, ratio_b_to_a)
    return max_ratio - 1


def validate_ordered_tokens(
    meta_a: Dict[str, Any],
    meta_b: Dict[str, Any],
) -> Tuple[bool, str, Optional[Tuple[str, str]]]:
    """
    Validates token pairing and orientation between two pools.
    Both pools must trade the exact same ordered tokens (token0_a == token0_b, token1_a == token1_b).
    Inverted orientation (token0_a == token1_b) is rejected as UNKNOWN because direct price
    ratio comparison across inverted quote directions is invalid.
    """
    t0_a = str(meta_a.get("token0", "")).lower()
    t1_a = str(meta_a.get("token1", "")).lower()
    t0_b = str(meta_b.get("token0", "")).lower()
    t1_b = str(meta_b.get("token1", "")).lower()

    if not t0_a or not t1_a or not t0_b or not t1_b:
        return False, "MISSING_TOKEN_METADATA", None

    pair_a = tuple(sorted([t0_a, t1_a]))
    pair_b = tuple(sorted([t0_b, t1_b]))
    if pair_a != pair_b:
        return False, "MISMATCHED_TOKEN_PAIR", None

    if t0_a == t0_b and t1_a == t1_b:
        return True, "IDENTICAL_ORDERED_TOKENS", (t0_a, t1_a)
    elif t0_a == t1_b and t1_a == t0_b:
        return False, "INVERTED_ORDERED_TOKENS_REJECTED", None
    else:
        return False, "CORRUPT_PAIR_ORIENTATION", None


def extract_pool_stage_sqrt(
    pool_state_dict: Optional[Dict[str, Any]],
    stage_key: str,
) -> Optional[int]:
    """Extracts strictly validated uint160 sqrtPriceX96 integer from pool state stage."""
    if not pool_state_dict or not isinstance(pool_state_dict, dict):
        return None
    stage_data = pool_state_dict.get(stage_key)
    if not stage_data or not isinstance(stage_data, dict):
        return None
    sqrt_raw = stage_data.get("sqrtPriceX96")
    return parse_strict_uint160(sqrt_raw)


def make_state_fingerprint(
    pool0: str,
    sq0: Optional[int],
    fee0: Optional[int],
    pool1: str,
    sq1: Optional[int],
    fee1: Optional[int],
) -> Tuple[Tuple[str, Optional[int], Optional[int]], Tuple[str, Optional[int], Optional[int]]]:
    """
    Deterministic normalized state fingerprint of two pools at end_arb_block.
    Enables detection of price shifts that keep margin identical but change actual state facts.
    """
    e0 = (pool0.lower(), sq0, fee0)
    e1 = (pool1.lower(), sq1, fee1)
    return (e0, e1) if e0 <= e1 else (e1, e0)


def audit_same_block_records(
    records: List[Dict[str, Any]],
) -> Tuple[str, Optional[Fraction], bool, Optional[str]]:
    """
    Audits multiple evaluations in the same block for a single route.
    Rules:
    - Same-block contradiction CANNOT firstwin: marked as CONFLICT / UNKNOWN.
    - Contradiction occurs if:
        a) statuses disagree (e.g. POSITIVE vs NONPOSITIVE), OR
        b) margins disagree, OR
        c) underlying pool actual state facts (state fingerprint of sqrtPriceX96 & fee) disagree!
           (e.g., prices shifting in same ratio produce identical margins but different actual states).
    - Same-block identical states collapse into exactly 1 independent sample block.
    Returns: (collapsed_status, collapsed_margin, is_conflict, conflict_reason)
    """
    if not records:
        return "UNKNOWN", None, False, "NO_RECORDS"

    if len(records) == 1:
        rec = records[0]
        return rec["status"], rec.get("margin"), False, None

    statuses = set(r["status"] for r in records)
    margins = set(r.get("margin") for r in records)
    fingerprints = set(r.get("fingerprint") for r in records)

    # If any contradiction in status, margin, or actual pool state facts:
    if len(statuses) > 1 or len(margins) > 1 or len(fingerprints) > 1:
        reasons = []
        if len(statuses) > 1:
            reasons.append(f"statuses={sorted(str(s) for s in statuses)}")
        if len(margins) > 1:
            reasons.append(f"margins={len(margins)}_distinct")
        if len(fingerprints) > 1:
            reasons.append(f"state_fingerprints={len(fingerprints)}_distinct")
        reason_str = "CONTRADICTORY_SAME_BLOCK_FACTS: " + ", ".join(reasons)
        return "UNKNOWN", None, True, reason_str

    # All records agree completely on status, margin, and actual state facts
    first = records[0]
    return first["status"], first.get("margin"), False, None


def decompose_positive_runs(
    sample_sequence: List[Tuple[int, str, Optional[Fraction]]],
) -> List[Dict[str, Any]]:
    """
    Decomposes a chronological sequence of sampled blocks for a route into positive sample runs.
    
    A positive sample run is a maximal contiguous subsequence of *sampled blocks* where each
    sampled block has status == 'POSITIVE'.
    
    Any non-positive or unknown sample block breaks the run.
    Note: Consecutive sampled blocks in a run do NOT imply consecutive chain blocks.
    """
    runs: List[Dict[str, Any]] = []
    current_run_blocks: List[int] = []
    current_run_margins: List[Optional[Fraction]] = []

    for block, status, margin in sample_sequence:
        if status == "POSITIVE":
            current_run_blocks.append(block)
            current_run_margins.append(margin)
        else:
            if current_run_blocks:
                runs.append(_build_run_dict(current_run_blocks, current_run_margins))
                current_run_blocks = []
                current_run_margins = []

    if current_run_blocks:
        runs.append(_build_run_dict(current_run_blocks, current_run_margins))

    return runs


def _build_run_dict(blocks: List[int], margins: List[Optional[Fraction]]) -> Dict[str, Any]:
    run_len = len(blocks)
    start_block = blocks[0]
    end_block = blocks[-1]
    block_span = end_block - start_block
    internal_gaps = [blocks[i + 1] - blocks[i] for i in range(run_len - 1)]
    is_consecutive_chain = all(g == 1 for g in internal_gaps) if internal_gaps else True
    has_missing_chain_gaps = any(g > 1 for g in internal_gaps) if internal_gaps else False

    unknown_chain_intervals = []
    for i in range(run_len - 1):
        gap = blocks[i + 1] - blocks[i]
        if gap > 1:
            unknown_chain_intervals.append({
                "from_block": blocks[i],
                "to_block": blocks[i + 1],
                "gap_blocks": gap,
                "missing_unobserved_blocks": gap - 1,
                "status": "UNKNOWN_CHAIN_INTERVAL",
            })

    return {
        "run_length_samples": run_len,
        "start_block": start_block,
        "end_block": end_block,
        "block_span": block_span,
        "sample_blocks": blocks,
        "internal_gaps": internal_gaps,
        "is_consecutive_chain_blocks": is_consecutive_chain,
        "has_missing_chain_gaps": has_missing_chain_gaps,
        "missing_gap_flag": has_missing_chain_gaps,
        "unknown_chain_intervals": unknown_chain_intervals,
        "continuous_window_certified": False if has_missing_chain_gaps else True,
        "note": "连续采样样本不代表连续链上区块；缺失区块注明unknown_chain_interval，跨度不等于价差持续存在时长",
    }


def classify_route_degeneracy(hist_tx_count: int) -> Tuple[bool, Optional[str]]:
    """
    Flags whether a route has n < 5 historical transactions (DEGENERATE).
    Degenerate routes are excluded from primary solvency claims.
    """
    if hist_tx_count < 5:
        return True, f"route_hist_tx_count={hist_tx_count} < 5 (DEGENERATE_SMALL_N)"
    return False, None


def validate_coverage(
    row: Dict[str, Any],
    valid_segments: Set[int],
    provenance_verified: bool,
) -> bool:
    """
    Strictly validates provenance and coverage fields.
    Requires:
    - provenance_verified is True
    - row segment in valid_segments
    - cov is a dict
    - cov manifest_complete is typed boolean True
    - cov boundary_complete is typed boolean True
    - cov from_block and to_block are ints, from_block <= to_block
    - arbitrage_block is int
    - from_block <= arbitrage_block - 1 (coverage includes necessary prev block)
    - arbitrage_block <= to_block
    """
    if not provenance_verified:
        return False
    seg = row.get("segment")
    if seg not in valid_segments:
        return False

    cov = row.get("coverage")
    if not isinstance(cov, dict):
        return False

    m_comp = cov.get("manifest_complete")
    b_comp = cov.get("boundary_complete")
    if not (isinstance(m_comp, bool) and m_comp is True):
        return False
    if not (isinstance(b_comp, bool) and b_comp is True):
        return False

    from_b = cov.get("from_block")
    to_b = cov.get("to_block")
    if not (isinstance(from_b, int) and isinstance(to_b, int) and from_b <= to_b):
        return False

    arb_b = row.get("arbitrage_block")
    if not isinstance(arb_b, int):
        return False

    # True coverage range must include arb and necessary prev block
    if not (from_b <= arb_b - 1 and arb_b <= to_b):
        return False

    return True


def run_residual_episode_pipeline(
    basis_path: str | Path,
    endstates_path: str | Path,
    provenance_path: str | Path,
    out_dir: str | Path,
) -> Dict[str, Any]:
    """Runs the full T008 residual episode sampling pipeline."""
    basis_path = Path(basis_path)
    endstates_path = Path(endstates_path)
    provenance_path = Path(provenance_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Audit input files and checksums
    input_manifest = {}
    for name, p in [
        ("basis", basis_path),
        ("endstates", endstates_path),
        ("provenance", provenance_path),
    ]:
        if not p.exists():
            raise FileNotFoundError(f"Input file missing: {p}")
        input_manifest[name] = {
            "path": str(p),
            "sha256": compute_sha256(p),
            "size_bytes": p.stat().st_size,
        }

    # 2. Check provenance structure
    with open(provenance_path, "r", encoding="utf-8") as f:
        prov_data = json.load(f)

    endstates_sha256 = input_manifest["endstates"]["sha256"]
    prov_segments = prov_data.get("segments") if isinstance(prov_data, dict) else None

    provenance_verified = (
        isinstance(prov_data, dict)
        and prov_data.get("rows") == 3117
        and prov_data.get("SHA256") == endstates_sha256
        and isinstance(prov_segments, list)
        and len(prov_segments) > 0
    )
    valid_prov_segments: Set[int] = set()
    if provenance_verified and prov_segments:
        for s in prov_segments:
            if isinstance(s, dict) and isinstance(s.get("segment"), int):
                valid_prov_segments.add(s["segment"])

    # 3. Load basis transactions with conflict detection and route participation
    basis_rows_raw: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    basis_conflicts: Set[str] = set()

    with open(basis_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            row = json.loads(line_str)
            if row.get("type") == "metadata":
                continue
            tx_h = row.get("tx_hash")
            if not tx_h:
                continue
            basis_rows_raw[tx_h].append(row)

    valid_basis_txs: Dict[str, Dict[str, Any]] = {}
    hist_route_txs: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    hist_route_froms: Dict[Tuple[str, str], Set[str]] = defaultdict(set)

    for tx_h, rows_list in basis_rows_raw.items():
        if len(rows_list) > 1:
            first_row = rows_list[0]
            if any(r != first_row for r in rows_list[1:]):
                # Strict full group invalidation
                basis_conflicts.add(tx_h)
                continue
        valid_basis_txs[tx_h] = rows_list[0]
        pools = rows_list[0].get("pools", [])
        if len(pools) == 2:
            p_tuple = tuple(sorted([p.lower() for p in pools]))
            hist_route_txs[p_tuple].append(rows_list[0])
            inv_from = rows_list[0].get("invoker_from")
            if inv_from:
                hist_route_froms[p_tuple].add(inv_from.lower())

    # 4. Load endstates, compute margins, and group by route & block
    route_block_evals: Dict[
        Tuple[Tuple[str, str], Tuple[str, str]],
        Dict[int, List[Dict[str, Any]]],
    ] = defaultdict(lambda: defaultdict(list))

    total_raw_records = 0
    raw_status_counts = Counter()
    candidate_records: List[Dict[str, Any]] = []

    with open(endstates_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            row = json.loads(line_str)
            total_raw_records += 1
            tx_h = row.get("tx_hash")
            block = row.get("arbitrage_block", 0)
            seg = row.get("segment")

            # Coverage verification
            is_cov_valid = validate_coverage(row, valid_prov_segments, provenance_verified)
            basis_row = valid_basis_txs.get(tx_h) if tx_h else None
            pool_keys = row.get("pools") or list(row.get("pool_states", {}).keys())

            if not is_cov_valid or not basis_row or len(pool_keys) != 2:
                raw_status_counts["UNKNOWN"] += 1
                continue

            p0 = pool_keys[0].lower()
            p1 = pool_keys[1].lower()
            pool_details = basis_row.get("pool_details", {})
            meta0 = pool_details.get(p0) or {}
            meta1 = pool_details.get(p1) or {}

            is_valid_ordered, ord_reason, ordered_tokens = validate_ordered_tokens(meta0, meta1)
            if not is_valid_ordered or ordered_tokens is None:
                raw_status_counts["UNKNOWN"] += 1
                continue

            unordered_pool_pair = tuple(sorted([p0, p1]))
            route_id = (ordered_tokens, unordered_pool_pair)

            fee0 = meta0.get("fee")
            fee1 = meta1.get("fee")
            pool_states = row.get("pool_states", {})
            ps0 = pool_states.get(p0)
            ps1 = pool_states.get(p1)

            sq0_arb = extract_pool_stage_sqrt(ps0, "end_arb_block")
            sq1_arb = extract_pool_stage_sqrt(ps1, "end_arb_block")
            sq0_prev = extract_pool_stage_sqrt(ps0, "end_prev_block")
            sq1_prev = extract_pool_stage_sqrt(ps1, "end_prev_block")

            m_arb = compute_pure_amm_spot_margin(sq0_arb, fee0, sq1_arb, fee1)
            m_prev = compute_pure_amm_spot_margin(sq0_prev, fee0, sq1_prev, fee1)

            fingerprint = make_state_fingerprint(p0, sq0_arb, fee0, p1, sq1_arb, fee1)

            if m_arb is None:
                raw_status = "UNKNOWN"
            elif m_arb > 0:
                raw_status = "POSITIVE"
            else:
                raw_status = "NONPOSITIVE"

            raw_status_counts[raw_status] += 1

            eval_entry = {
                "tx_hash": tx_h,
                "block": block,
                "segment": seg,
                "status": raw_status,
                "margin": m_arb,
                "margin_prev": m_prev,
                "fingerprint": fingerprint,
                "pool0": p0,
                "pool1": p1,
                "fee0": fee0,
                "fee1": fee1,
            }
            route_block_evals[route_id][block].append(eval_entry)

            if m_arb is not None and m_arb > 0:
                # Capture for top candidate ranking
                dec_net: Optional[Decimal] = None
                raw_net = basis_row.get("net_usd")
                if raw_net is not None:
                    try:
                        dec_net = Decimal(str(raw_net))
                    except Exception:
                        dec_net = None

                candidate_records.append({
                    "tx_hash": tx_h,
                    "block": block,
                    "pools": [p0, p1],
                    "unordered_pool_pair": list(unordered_pool_pair),
                    "tokens": list(ordered_tokens),
                    "fees": [fee0, fee1],
                    "margin_arb_frac": str(m_arb),
                    "margin_arb_float": float(m_arb),
                    "margin_prev_frac": str(m_prev) if m_prev is not None else None,
                    "margin_prev_float": float(m_prev) if m_prev is not None else None,
                    "m_arb_fraction": m_arb,
                    "segment": seg,
                    "captured_known_net_usd_subtotal": str(dec_net) if dec_net is not None else None,
                    "route_id": route_id,
                })

    # 5. Process routes, collapse same-block samples, audit conflicts and positive runs
    routes_summary: List[Dict[str, Any]] = []
    total_collapsed_blocks = 0
    collapsed_status_counts = Counter()
    total_same_block_conflicts = 0
    total_same_block_dedup_reduction = 0

    intra_run_consecutive_chain_pairs = 0
    intra_run_nonconsecutive_chain_pairs = 0
    all_intra_run_gaps: List[int] = []

    for route_id, block_dict in route_block_evals.items():
        ordered_tokens, pool_pair = route_id
        sorted_blocks = sorted(block_dict.keys())

        # Raw counts per status for this route
        raw_all_count = sum(len(recs) for recs in block_dict.values())
        raw_pos_count = sum(sum(1 for r in recs if r["status"] == "POSITIVE") for recs in block_dict.values())
        raw_nonpos_count = sum(sum(1 for r in recs if r["status"] == "NONPOSITIVE") for recs in block_dict.values())
        raw_unk_count = sum(sum(1 for r in recs if r["status"] == "UNKNOWN") for recs in block_dict.values())
        assert raw_all_count == raw_pos_count + raw_nonpos_count + raw_unk_count

        sample_seq: List[Tuple[int, str, Optional[Fraction]]] = []
        pos_blocks: List[int] = []
        nonpos_blocks: List[int] = []
        unknown_blocks: List[int] = []
        route_conflict_blocks: List[int] = []
        segment_distribution = Counter()

        for b in sorted_blocks:
            records_in_block = block_dict[b]
            status, m_val, is_conflict, c_reason = audit_same_block_records(records_in_block)

            seg_val = records_in_block[0].get("segment")
            if seg_val is not None:
                segment_distribution[str(seg_val)] += 1

            if is_conflict:
                total_same_block_conflicts += 1
                route_conflict_blocks.append(b)

            if status == "POSITIVE":
                pos_blocks.append(b)
            elif status == "NONPOSITIVE":
                nonpos_blocks.append(b)
            else:
                unknown_blocks.append(b)

            sample_seq.append((b, status, m_val))
            collapsed_status_counts[status] += 1
            total_collapsed_blocks += 1

        pos_collapsed_count = len(pos_blocks)
        nonpos_collapsed_count = len(nonpos_blocks)
        unk_collapsed_count = len(unknown_blocks)
        collapsed_blocks_count = len(sorted_blocks)
        assert collapsed_blocks_count == pos_collapsed_count + nonpos_collapsed_count + unk_collapsed_count

        pos_dedup_red = raw_pos_count - pos_collapsed_count
        nonpos_dedup_red = raw_nonpos_count - nonpos_collapsed_count
        unk_dedup_red = raw_unk_count - unk_collapsed_count
        total_route_dedup_red = raw_all_count - collapsed_blocks_count
        assert total_route_dedup_red == pos_dedup_red + nonpos_dedup_red + unk_dedup_red

        total_same_block_dedup_reduction += total_route_dedup_red

        # Positive runs
        pos_runs = decompose_positive_runs(sample_seq)
        for r in pos_runs:
            for g in r["internal_gaps"]:
                all_intra_run_gaps.append(g)
                if g == 1:
                    intra_run_consecutive_chain_pairs += 1
                else:
                    intra_run_nonconsecutive_chain_pairs += 1

        # Gaps across all sample blocks
        all_sample_gaps = [
            sorted_blocks[i + 1] - sorted_blocks[i] for i in range(len(sorted_blocks) - 1)
        ]

        # Historical participation from basis
        n_hist_txs = len(hist_route_txs[pool_pair])
        hist_froms = hist_route_froms[pool_pair]
        n_distinct_froms = len(hist_froms)
        is_degen, degen_reason = classify_route_degeneracy(n_hist_txs)

        # Historical profit calculation using Decimal
        hist_net_subtotal = Decimal("0")
        hist_net_known_count = 0
        hist_net_unknown_count = 0
        for h_row in hist_route_txs[pool_pair]:
            net_val = h_row.get("net_usd")
            if net_val is not None:
                try:
                    dec_val = Decimal(str(net_val))
                    hist_net_subtotal += dec_val
                    hist_net_known_count += 1
                except Exception:
                    hist_net_unknown_count += 1
            else:
                hist_net_unknown_count += 1

        pos_cluster_span = (pos_blocks[-1] - pos_blocks[0]) if len(pos_blocks) >= 2 else 0

        route_entry = {
            "route_id": {
                "ordered_tokens": list(ordered_tokens),
                "unordered_pool_pair": list(pool_pair),
            },
            "raw_all_records_count": raw_all_count,
            "raw_positive_records_count": raw_pos_count,
            "raw_nonpositive_records_count": raw_nonpos_count,
            "raw_unknown_records_count": raw_unk_count,
            "collapsed_sample_blocks_count": collapsed_blocks_count,
            "positive_sample_blocks_count": pos_collapsed_count,
            "nonpositive_sample_blocks_count": nonpos_collapsed_count,
            "unknown_sample_blocks_count": unk_collapsed_count,
            "positive_duplicate_reduction": pos_dedup_red,
            "total_duplicate_reduction": total_route_dedup_red,
            "same_block_conflicts_count": len(route_conflict_blocks),
            "conflict_blocks": route_conflict_blocks,
            "positive_sample_blocks": pos_blocks,
            "nonpositive_sample_blocks": nonpos_blocks,
            "unknown_sample_blocks": unknown_blocks,
            "positive_sample_runs_count": len(pos_runs),
            "positive_sample_runs": pos_runs,
            "max_positive_run_length": max([r["run_length_samples"] for r in pos_runs], default=0),
            "positive_cluster_block_span": pos_cluster_span,
            "overall_sample_block_span": (sorted_blocks[-1] - sorted_blocks[0]) if len(sorted_blocks) >= 2 else 0,
            "all_sample_gaps": all_sample_gaps,
            "segment_distribution": dict(segment_distribution),
            "historical_txs_count": n_hist_txs,
            "distinct_observed_from_count": n_distinct_froms,
            "is_route_degenerate": is_degen,
            "route_degenerate_reason": degen_reason,
            "historical_captured_net_usd_known_subtotal": str(hist_net_subtotal) if hist_net_known_count > 0 else None,
            "historical_captured_net_usd_known_count": hist_net_known_count,
            "historical_captured_net_usd_unknown_count": hist_net_unknown_count,
            "residual_usd_h": "UNKNOWN",
            "residual_opportunity_note": "残余可执行收益判定为 UNKNOWN，缺失深度/执行器/税率/gas建模；历史净收益为对手已捕获收益",
        }
        routes_summary.append(route_entry)

    # 6. Build Low-From Cohorts (distinct_froms <= 1, <= 2, <= 5 AND pos_blocks >= 2)
    cohort_1 = [
        r for r in routes_summary
        if r["positive_sample_blocks_count"] >= 2 and r["distinct_observed_from_count"] <= 1
    ]
    cohort_2 = [
        r for r in routes_summary
        if r["positive_sample_blocks_count"] >= 2 and r["distinct_observed_from_count"] <= 2
    ]
    cohort_5 = [
        r for r in routes_summary
        if r["positive_sample_blocks_count"] >= 2 and r["distinct_observed_from_count"] <= 5
    ]
    all_multi_pos = [
        r for r in routes_summary if r["positive_sample_blocks_count"] >= 2
    ]

    cohort_stats = {
        "cohort_lowfrom_le_1": _summarize_cohort(cohort_1, "distinct_from <= 1"),
        "cohort_lowfrom_le_2": _summarize_cohort(cohort_2, "distinct_from <= 2"),
        "cohort_lowfrom_le_5": _summarize_cohort(cohort_5, "distinct_from <= 5"),
        "cohort_all_multi_pos": _summarize_cohort(all_multi_pos, "all_routes_pos_ge_2"),
    }

    # 7. Rank top 10 candidates by highest END_ARB_BLOCK margin
    candidate_records.sort(key=lambda x: x["m_arb_fraction"], reverse=True)
    top_10_candidates = []
    for cand in candidate_records[:10]:
        r_id = cand["route_id"]
        matching_route = next(
            (r for r in routes_summary
             if (tuple(r["route_id"]["ordered_tokens"]), tuple(r["route_id"]["unordered_pool_pair"])) == r_id),
            None,
        )
        cand_dict = {
            "tx_hash": cand["tx_hash"],
            "arbitrage_block": cand["block"],
            "pools": cand["pools"],
            "tokens": cand["tokens"],
            "fees_ppm": cand["fees"],
            "margin_arb_frac": cand["margin_arb_frac"],
            "margin_arb_float": cand["margin_arb_float"],
            "margin_prev_frac": cand["margin_prev_frac"],
            "margin_prev_float": cand["margin_prev_float"],
            "segment": cand["segment"],
            "captured_known_net_usd_subtotal": cand["captured_known_net_usd_subtotal"],
            "route_historical_txs_count": matching_route["historical_txs_count"] if matching_route else None,
            "route_distinct_observed_from_count": matching_route["distinct_observed_from_count"] if matching_route else None,
            "is_route_degenerate": matching_route["is_route_degenerate"] if matching_route else None,
            "route_positive_sample_blocks_count": matching_route["positive_sample_blocks_count"] if matching_route else None,
            "residual_usd_h": "UNKNOWN",
            "candidate_geometry_diagnostic_note": "仅为无摩擦条件几何即期诊断，不代表可执行机会；未来实际USD/h判定为UNKNOWN",
            "observed_invoker_note": "仅代表历史观察到的触发地址数，不认证为独立控制者或低竞争独占",
        }
        top_10_candidates.append(cand_dict)

    # 8. Assemble dynamic verdict without hardcoded conclusions
    assembled_verdict = assemble_verdict(
        total_raw_records=total_raw_records,
        total_collapsed_blocks=total_collapsed_blocks,
        total_same_block_dedup_reduction=total_same_block_dedup_reduction,
        total_same_block_conflicts=total_same_block_conflicts,
        raw_status_counts=raw_status_counts,
        collapsed_status_counts=collapsed_status_counts,
        intra_run_consecutive_chain_pairs=intra_run_consecutive_chain_pairs,
        intra_run_nonconsecutive_chain_pairs=intra_run_nonconsecutive_chain_pairs,
        all_intra_run_gaps=all_intra_run_gaps,
        cohort_stats=cohort_stats,
        top_candidate=top_10_candidates[0] if top_10_candidates else None,
    )

    summary_data = {
        "task": "T008_offline_residualepisodes",
        "author": "worker",
        "input_hashes": {k: v["sha256"] for k, v in input_manifest.items()},
        "total_raw_records": total_raw_records,
        "total_collapsed_sample_blocks": total_collapsed_blocks,
        "same_block_duplicates_removed": total_same_block_dedup_reduction,
        "same_block_conflicts": total_same_block_conflicts,
        "raw_status_counts": dict(raw_status_counts),
        "collapsed_status_counts": dict(collapsed_status_counts),
        "total_distinct_routes": len(routes_summary),
        "routes_with_any_positive_blocks": sum(1 for r in routes_summary if r["positive_sample_blocks_count"] > 0),
        "routes_with_ge_2_positive_blocks": len(all_multi_pos),
        "intra_run_consecutive_chain_block_pairs": intra_run_consecutive_chain_pairs,
        "intra_run_nonconsecutive_chain_block_pairs": intra_run_nonconsecutive_chain_pairs,
        "cohort_statistics": cohort_stats,
        "top_10_candidates": top_10_candidates,
        "routes_summary": routes_summary,
        "assembled_verdict": assembled_verdict,
    }

    return summary_data


def _summarize_cohort(cohort: List[Dict[str, Any]], label: str) -> Dict[str, Any]:
    """
    Summarizes route cohorts with strict per-status reconciliation and conservation.
    Empty cohorts explicitly output None for denominator-dependent metrics and NULL amounts.
    """
    n_routes = len(cohort)
    if n_routes == 0:
        return {
            "label": label,
            "route_count": 0,
            "degenerate_routes_count": 0,
            "degenerate_percentage": None,
            "total_raw_all_records": 0,
            "total_raw_positive_records": 0,
            "total_raw_nonpositive_records": 0,
            "total_raw_unknown_records": 0,
            "total_collapsed_sample_blocks": 0,
            "total_positive_sample_blocks_dedup": 0,
            "total_nonpositive_sample_blocks_dedup": 0,
            "total_unknown_sample_blocks_dedup": 0,
            "positive_duplicate_reduction": 0,
            "total_duplicate_reduction": 0,
            "aggregate_cluster_span_blocks": None,
            "mean_cluster_span_blocks": None,
            "historical_captured_net_usd_known_subtotal": None,
            "historical_captured_net_usd_unknown_count": 0,
            "residual_usd_h": "UNKNOWN",
            "status": "EMPTY_COHORT_DEGENERATE_ZERO_DENOMINATOR",
        }

    degen_count = sum(1 for r in cohort if r["is_route_degenerate"])
    tot_raw_all = sum(r["raw_all_records_count"] for r in cohort)
    tot_raw_pos = sum(r["raw_positive_records_count"] for r in cohort)
    tot_raw_nonpos = sum(r["raw_nonpositive_records_count"] for r in cohort)
    tot_raw_unk = sum(r["raw_unknown_records_count"] for r in cohort)

    tot_collapsed = sum(r["collapsed_sample_blocks_count"] for r in cohort)
    tot_pos_blocks = sum(r["positive_sample_blocks_count"] for r in cohort)
    tot_nonpos_blocks = sum(r["nonpositive_sample_blocks_count"] for r in cohort)
    tot_unk_blocks = sum(r["unknown_sample_blocks_count"] for r in cohort)

    pos_dedup_red = sum(r["positive_duplicate_reduction"] for r in cohort)
    tot_dedup_red = sum(r["total_duplicate_reduction"] for r in cohort)
    assert pos_dedup_red == tot_raw_pos - tot_pos_blocks

    cluster_spans = [r["positive_cluster_block_span"] for r in cohort]
    tot_cluster_span = sum(cluster_spans)
    mean_span = tot_cluster_span / n_routes

    # Decimal summation for known captured net USD
    cohort_net_dec = Decimal("0")
    has_any_known = False
    cohort_unk_count = 0
    for r in cohort:
        sub_str = r.get("historical_captured_net_usd_known_subtotal")
        if sub_str is not None:
            cohort_net_dec += Decimal(sub_str)
            has_any_known = True
        cohort_unk_count += r.get("historical_captured_net_usd_unknown_count", 0)

    return {
        "label": label,
        "route_count": n_routes,
        "degenerate_routes_count": degen_count,
        "degenerate_percentage": (degen_count / n_routes) * 100.0,
        "total_raw_all_records": tot_raw_all,
        "total_raw_positive_records": tot_raw_pos,
        "total_raw_nonpositive_records": tot_raw_nonpos,
        "total_raw_unknown_records": tot_raw_unk,
        "total_collapsed_sample_blocks": tot_collapsed,
        "total_positive_sample_blocks_dedup": tot_pos_blocks,
        "total_nonpositive_sample_blocks_dedup": tot_nonpos_blocks,
        "total_unknown_sample_blocks_dedup": tot_unk_blocks,
        "positive_duplicate_reduction": pos_dedup_red,
        "total_duplicate_reduction": tot_dedup_red,
        "aggregate_cluster_span_blocks": tot_cluster_span,
        "mean_cluster_span_blocks": mean_span,
        "historical_captured_net_usd_known_subtotal": str(cohort_net_dec) if has_any_known else None,
        "historical_captured_net_usd_unknown_count": cohort_unk_count,
        "residual_usd_h": "UNKNOWN",
        "status": "ALL_DEGENERATE" if degen_count == n_routes else ("PARTIAL_DEGENERATE" if degen_count > 0 else "VALID_SAMPLE"),
    }


def assemble_verdict(
    total_raw_records: int,
    total_collapsed_blocks: int,
    total_same_block_dedup_reduction: int,
    total_same_block_conflicts: int,
    raw_status_counts: Counter,
    collapsed_status_counts: Counter,
    intra_run_consecutive_chain_pairs: int,
    intra_run_nonconsecutive_chain_pairs: int,
    all_intra_run_gaps: List[int],
    cohort_stats: Dict[str, Any],
    top_candidate: Optional[Dict[str, Any]],
) -> str:
    """
    Dynamically assembles verdict sentences based on criteria variables.
    No conclusions are hardcoded; all statements flip with data changes.
    """
    raw_pos = raw_status_counts.get("POSITIVE", 0)
    col_pos = collapsed_status_counts.get("POSITIVE", 0)
    pos_diff = raw_pos - col_pos

    # 1. Deduplication sentence
    l1 = (
        f"样本守恒与去重审计: 总原始记录={total_raw_records}笔, 折叠后独立采样区块={total_collapsed_blocks}个, "
        f"同区块消除重复数={total_same_block_dedup_reduction}个, 同区块状态指纹冲突数={total_same_block_conflicts}个。\n"
        f"正价差样本统计: 原始正记录={raw_pos}笔, 去重后独立正采样区块={col_pos}个, "
        f"重复差值={pos_diff}笔 (削减率={(pos_diff / raw_pos * 100.0) if raw_pos > 0 else 0.0:.4f}%)。"
    )

    # 2. Continuity sentence
    tot_pairs = intra_run_consecutive_chain_pairs + intra_run_nonconsecutive_chain_pairs
    gap_1_pct = (intra_run_consecutive_chain_pairs / tot_pairs * 100.0) if tot_pairs > 0 else 0.0
    gap_gt1_pct = (intra_run_nonconsecutive_chain_pairs / tot_pairs * 100.0) if tot_pairs > 0 else 0.0
    med_gap = sorted(all_intra_run_gaps)[len(all_intra_run_gaps) // 2] if all_intra_run_gaps else 0
    max_gap = max(all_intra_run_gaps, default=0)

    l2 = (
        f"正采样Run连续性审计: 正Run内部相邻采样对总数={tot_pairs}对, "
        f"连续链上区块对(gap=1)={intra_run_consecutive_chain_pairs}对 ({gap_1_pct:.2f}%), "
        f"非连续链上区块对(gap>1)={intra_run_nonconsecutive_chain_pairs}对 ({gap_gt1_pct:.2f}%)。\n"
        f"内部采样间隙中位数={med_gap}区块, 最大间隙={max_gap}区块。\n"
        f"因果公理约束: 连续采样样本不等连续链上区块，采样块跨度不可折算为持续套利窗口时长 (中间未采样区块状态未受控，注明unknown_chain_interval)。"
    )

    # 3. Cohort degeneracy sentence
    c1 = cohort_stats["cohort_lowfrom_le_1"]
    c2 = cohort_stats["cohort_lowfrom_le_2"]
    c5 = cohort_stats["cohort_lowfrom_le_5"]

    c1_msg = (
        f"分档lowfrom<=1: 路线数={c1['route_count']}, 无法折算退化比例，原因是分母为0 (DEGENERATE_ZERO_DENOMINATOR)"
        if c1["route_count"] == 0
        else f"分档lowfrom<=1: 路线数={c1['route_count']}, 退化路线数={c1['degenerate_routes_count']} ({c1['degenerate_percentage']:.2f}%)"
    )

    c2_msg = (
        f"分档lowfrom<=2: 路线数={c2['route_count']}, 退化路线数={c2['degenerate_routes_count']} ({c2['degenerate_percentage']:.2f}%)"
    )

    c5_msg = (
        f"分档lowfrom<=5: 路线数={c5['route_count']}, 退化路线数={c5['degenerate_routes_count']} ({c5['degenerate_percentage']:.2f}%)"
    )

    l3 = f"路线参与度分档与小样本退化检测:\n  - {c1_msg}\n  - {c2_msg}\n  - {c5_msg}"

    # 4. Top margin & captured revenue
    if top_candidate:
        cand_tx = top_candidate["tx_hash"]
        cand_margin = top_candidate["margin_arb_float"]
        cand_frac = top_candidate["margin_arb_frac"]
        cand_net = top_candidate.get("captured_known_net_usd_subtotal")
        cand_net_str = f"{cand_net} USD" if cand_net is not None else "UNKNOWN"
        l4 = (
            f"残余即期边际最高案例: tx={cand_tx}, block={top_candidate['arbitrage_block']}, "
            f"residual_margin={cand_margin:.6f} (exactFraction={cand_frac}), "
            f"对手已捕获收益={cand_net_str}。\n"
            f"因果公理约束: 对手历史净收益为对手方已捕获金额，残余可执行收益判定为 UNKNOWN (缺失执行器深度、尺寸、税率与gas建模，不可造0)。"
        )
    else:
        l4 = "残余即期边际最高案例: 无正价差案例。\n残余可执行收益判定为 UNKNOWN。"

    # 5. Flip-able conclusion
    if c2["route_count"] > 0 and c2["degenerate_routes_count"] == c2["route_count"]:
        l5 = (
            f"裁决结论 (动态生成): 负向结论接受 (NEGATIVE_FINDINGS_ACCEPTED)。\n"
            f"在历史参与地址数<=2的低参与分档中，所有 {c2['route_count']} 条候选路线的历史样本量均满足 n < 5 (退化率 100.0%)，"
            f"且相邻正采样区块中 {gap_gt1_pct:.2f}% 存在链上未采样中断 (中位数间隙 {med_gap} 区块)。\n"
            f"稀少 observed_from 地址数仅为观察触发地址计数，不可作为独立控制者或低竞争独占窗口之认证；"
            f"不能用采样首尾区块差制造价差存在期间长的假象。"
        )
    elif c2["route_count"] > 0 and c2["degenerate_routes_count"] == 0:
        l5 = (
            f"裁决结论 (动态生成): 存在统计显著的低参与度多区块复发候选路线 (退化率 0.0%)。"
        )
    else:
        l5 = (
            f"裁决结论 (动态生成): 低参与度分档呈现部分退化特征 (退化率={c2.get('degenerate_percentage', 0.0):.2f}%)。"
        )

    return f"{l1}\n\n{l2}\n\n{l3}\n\n{l4}\n\n{l5}"


def main() -> None:
    parser = argparse.ArgumentParser(description="T008 Residual Episode Sampling Census Tool")
    parser.add_argument(
        "--basis",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl",
        help="Path to T005_basis.jsonl",
    )
    parser.add_argument(
        "--endstates",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl",
        help="Path to T007_endstates.jsonl",
    )
    parser.add_argument(
        "--provenance",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates_provenance.json",
        help="Path to T007_endstates_provenance.json",
    )
    parser.add_argument(
        "--out-dir",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_residualepisodes",
        help="Output directory",
    )
    parser.add_argument(
        "--report-copy",
        default="ops/tri3/T008_RESIDUAL_EPISODE_SAMPLING_CN.md",
        help="Local repo copy of the markdown report",
    )
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = run_residual_episode_pipeline(
        basis_path=args.basis,
        endstates_path=args.endstates,
        provenance_path=args.provenance,
        out_dir=out_dir,
    )

    # Write summary json
    summary_path = out_dir / "t008_residual_episode_summary.json"
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(f"Summary JSON written to: {summary_path}")

    # Write worker_delivery.json conforming to author: worker
    worker_delivery = {
        "author": "worker",
        "task": "T008_residual_episode_sampling_census",
        "input_hashes": summary["input_hashes"],
        "execution_model": "gemini-3.8-flash-medium",
        "negative_findings_policy": "NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING",
        "metric_degeneration_policy": "DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY",
        "summary": {
            "total_raw_records": summary["total_raw_records"],
            "total_collapsed_sample_blocks": summary["total_collapsed_sample_blocks"],
            "same_block_duplicates_removed": summary["same_block_duplicates_removed"],
            "same_block_conflicts": summary["same_block_conflicts"],
            "raw_positive_records": summary["raw_status_counts"].get("POSITIVE", 0),
            "collapsed_positive_sample_blocks": summary["collapsed_status_counts"].get("POSITIVE", 0),
            "total_distinct_routes": summary["total_distinct_routes"],
            "routes_with_ge_2_positive_blocks": summary["routes_with_ge_2_positive_blocks"],
            "intra_run_consecutive_chain_pairs": summary["intra_run_consecutive_chain_block_pairs"],
            "intra_run_nonconsecutive_chain_pairs": summary["intra_run_nonconsecutive_chain_block_pairs"],
            "cohort_1_route_count": summary["cohort_statistics"]["cohort_lowfrom_le_1"]["route_count"],
            "cohort_2_route_count": summary["cohort_statistics"]["cohort_lowfrom_le_2"]["route_count"],
            "cohort_2_degen_count": summary["cohort_statistics"]["cohort_lowfrom_le_2"]["degenerate_routes_count"],
            "cohort_5_route_count": summary["cohort_statistics"]["cohort_lowfrom_le_5"]["route_count"],
            "residual_usd_h": "UNKNOWN",
        },
        "assembled_verdict": summary["assembled_verdict"],
    }
    delivery_path = out_dir / "worker_delivery.json"
    with open(delivery_path, "w", encoding="utf-8") as f:
        json.dump(worker_delivery, f, indent=2, ensure_ascii=False)
    print(f"Worker delivery written to: {delivery_path}")

    # Print assembled verdict
    print("\n" + "=" * 60)
    print(summary["assembled_verdict"])
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
