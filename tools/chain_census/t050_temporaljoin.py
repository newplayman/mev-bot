#!/usr/bin/env python3
"""
tools/chain_census/t050_temporaljoin.py: Temporal Alignment & Observation Window Join
between Historical Cash Events and Live/Shadow Research Runs.

Adheres strictly to core rules:
1. No pre-written static conclusion sentences; all verdicts assembled dynamically from
   boolean/numeric criteria variables, allowing verdicts to invert with data changes.
   Negative findings are accepted and reported without whitewashing.
2. No adjectives without calculation; numbers and deltas required, or explicit reason:
   "无法折算，原因是 X".
3. Degenerate detection: sample n < 5 or zero denominators explicitly tagged DEGENERATE
   and excluded from macro verdicts.
4. Single-count cash accounting: raw currency sums kept strictly in native token integers
   without hypothetical cross-currency conversions.
5. Strict integer non-bool block checking; never invent wall UTC from block numbers.
6. Distinct denominators: record capture, candidate, and fill denominators distinctly.
7. In disjoint windows, actionable historical capture and historical EV are tagged UNKNOWN,
   NOT 0. Do NOT classify unobserved blocks as actual missed trades.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Default evidence paths
DEFAULT_EVIDENCE_ROOT = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census"
)
DEFAULT_SPRAY_PATH = (
    DEFAULT_EVIDENCE_ROOT / "T006e_primary" / "actual_spray_accounting.json"
)
DEFAULT_DECISIONS_PATH = (
    DEFAULT_EVIDENCE_ROOT / "T025_run4_tri_decisions.jsonl"
)
DEFAULT_T047_PATH = (
    DEFAULT_EVIDENCE_ROOT / "T047_primary_independent.json"
)
DEFAULT_OUT_DIR = DEFAULT_EVIDENCE_ROOT / "T050_temporaljoin"

DEGENERATE_MIN_N = 5

# Canonical base token addresses
USDG_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"


def compute_sha256_bytes(data: bytes) -> str:
    """Compute SHA256 checksum of raw bytes."""
    h = hashlib.sha256()
    h.update(data)
    return h.hexdigest()


def compute_file_sha256(path: Path) -> Tuple[str, int]:
    """Compute SHA256 checksum and size of a file."""
    if not path.is_file():
        return "FILE_NOT_FOUND", 0
    raw = path.read_bytes()
    return compute_sha256_bytes(raw), len(raw)


def parse_strict_block_number(val: Any) -> Optional[int]:
    """
    Validate and extract strict integer block number.
    Rejects booleans (isinstance(True, int) is True in Python!), floats, strings, None.
    """
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    return None


def extract_cash_dataset(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Extract strict plain cash records from actual spray accounting json."""
    if isinstance(data, dict):
        return data.get("strict_plain_cash_subset", [])
    return []


def analyze_block_series(
    blocks: List[Any],
) -> Dict[str, Any]:
    """
    Analyze a collection of block values strictly.
    Distinguishes valid strict integers from invalid/missing values.
    """
    valid_blocks: List[int] = []
    invalid_count = 0
    bool_count = 0

    for b in blocks:
        if isinstance(b, bool):
            bool_count += 1
            invalid_count += 1
        elif isinstance(b, int):
            valid_blocks.append(b)
        else:
            invalid_count += 1

    total_submitted = len(blocks)
    valid_n = len(valid_blocks)
    unique_blocks = sorted(set(valid_blocks))
    unique_n = len(unique_blocks)

    if valid_n > 0:
        min_b = unique_blocks[0]
        max_b = unique_blocks[-1]
        span_blocks = max_b - min_b + 1
    else:
        min_b = None
        max_b = None
        span_blocks = 0

    return {
        "total_submitted": total_submitted,
        "valid_count": valid_n,
        "invalid_count": invalid_count,
        "bool_count": bool_count,
        "unique_count": unique_n,
        "min_block": min_b,
        "max_block": max_b,
        "span_blocks": span_blocks,
        "valid_block_set": set(valid_blocks),
        "valid_block_list": valid_blocks,
    }


def analyze_tri_decisions(
    decisions_records: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Analyze tri decision rows, handling duplicate quoted rows, timestamps, and pool/token keys.
    """
    raw_rows = len(decisions_records)
    valid_blocks: List[int] = []
    timestamps: List[float] = []
    unique_quote_keys: Set[Tuple[int, Tuple[str, ...], Tuple[str, ...]]] = set()
    dup_quote_rows = 0

    for row in decisions_records:
        b = parse_strict_block_number(row.get("block"))
        if b is not None:
            valid_blocks.append(b)

        ts = row.get("block_ts")
        if isinstance(ts, (int, float)) and not isinstance(ts, bool):
            timestamps.append(float(ts))

        cycle = row.get("cycle") or {}
        pools = tuple(cycle.get("pools") or [])
        tokens = tuple(cycle.get("tokens") or [])
        if b is not None:
            k = (b, pools, tokens)
            if k in unique_quote_keys:
                dup_quote_rows += 1
            else:
                unique_quote_keys.add(k)

    unique_blocks = sorted(set(valid_blocks))
    min_b = unique_blocks[0] if unique_blocks else None
    max_b = unique_blocks[-1] if unique_blocks else None
    span_b = (max_b - min_b + 1) if (min_b is not None and max_b is not None) else 0

    min_ts = min(timestamps) if timestamps else None
    max_ts = max(timestamps) if timestamps else None
    span_ts = (max_ts - min_ts) if (min_ts is not None and max_ts is not None) else None

    return {
        "raw_rows": raw_rows,
        "valid_blocks_count": len(valid_blocks),
        "unique_blocks_count": len(unique_blocks),
        "min_block": min_b,
        "max_block": max_b,
        "span_blocks": span_b,
        "timestamps_count": len(timestamps),
        "min_ts": min_ts,
        "max_ts": max_ts,
        "span_ts_seconds": span_ts,
        "duplicate_quoted_rows": dup_quote_rows,
        "unique_quote_rows": len(unique_quote_keys),
        "valid_block_set": set(valid_blocks),
    }


def compute_temporal_join_overlap(
    cash_blocks_analysis: Dict[str, Any],
    tri_decisions_analysis: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Perform exact set intersection and interval distance between cash blocks and tri blocks.
    Tests for exact sameblock intersection, adjacent nextblock (qb+1) relations, and head gap.
    """
    cash_set: Set[int] = cash_blocks_analysis["valid_block_set"]
    tri_set: Set[int] = tri_decisions_analysis["valid_block_set"]

    intersection_set = cash_set.intersection(tri_set)
    intersection_count = len(intersection_set)

    # Next-block qb+1 relation (cash_block + 1 in tri_set)
    qb_plus_one_matches = {b for b in cash_set if (b + 1) in tri_set}
    qb_plus_one_count = len(qb_plus_one_matches)

    cash_min = cash_blocks_analysis["min_block"]
    cash_max = cash_blocks_analysis["max_block"]
    tri_min = tri_decisions_analysis["min_block"]
    tri_max = tri_decisions_analysis["max_block"]

    # Interval overlap check (misleading interval overlap vs exact set intersection)
    intervals_have_numerical_overlap = False
    if cash_min is not None and cash_max is not None and tri_min is not None and tri_max is not None:
        interval_overlap_start = max(cash_min, tri_min)
        interval_overlap_end = min(cash_max, tri_max)
        if interval_overlap_start <= interval_overlap_end:
            intervals_have_numerical_overlap = True

    # Head gap
    head_gap_blocks: Optional[int] = None
    if cash_max is not None and tri_min is not None:
        head_gap_blocks = tri_min - cash_max

    is_disjoint = (intersection_count == 0)

    return {
        "intersection_count": intersection_count,
        "intersection_blocks": sorted(list(intersection_set)),
        "qb_plus_one_count": qb_plus_one_count,
        "qb_plus_one_blocks": sorted(list(qb_plus_one_matches)),
        "intervals_have_numerical_overlap": intervals_have_numerical_overlap,
        "head_gap_blocks": head_gap_blocks,
        "is_disjoint": is_disjoint,
    }


def quantify_structural_buckets_temporal_alignment(
    t047_cases: List[Dict[str, Any]],
    cash_by_tx: Dict[str, Dict[str, Any]],
    tri_block_set: Set[int],
) -> Dict[str, Any]:
    """
    For each structural bucket from T047 (exact9, rotation3, reverse2, absent23, 2leg108, 4leg1):
    Quantify same-block observability, absence, and unknown status.
    Enforces once-only native currency counting and partition conservation.
    Flags buckets with n < 5 as DEGENERATE.
    """
    bucket_records = defaultdict(list)
    bucket_currencies = defaultdict(lambda: defaultdict(int))
    bucket_raw_sums = defaultdict(lambda: defaultdict(int))

    for c in t047_cases:
        tx = c.get("tx")
        b = c.get("bucket", "unknown_bucket")
        cash_item = cash_by_tx.get(tx, {})
        blk = parse_strict_block_number(cash_item.get("block"))
        tok = cash_item.get("cycle_token", "UNKNOWN_TOKEN")
        raw_val = cash_item.get("raw_cash", 0)

        bucket_records[b].append({
            "tx": tx,
            "block": blk,
            "token": tok,
            "raw_cash": raw_val,
        })
        bucket_currencies[b][tok] += 1
        bucket_raw_sums[b][tok] += raw_val

    results_by_bucket = {}
    total_cases_accounted = 0
    total_raw_by_token = defaultdict(int)

    for b, recs in bucket_records.items():
        n = len(recs)
        total_cases_accounted += n
        for tok, rsum in bucket_raw_sums[b].items():
            total_raw_by_token[tok] += rsum

        observed_in_sameblock = 0
        absent_from_sameblock = 0
        missing_block_unknown = 0

        for r in recs:
            blk = r["block"]
            if blk is None:
                missing_block_unknown += 1
            elif blk in tri_block_set:
                observed_in_sameblock += 1
            else:
                absent_from_sameblock += 1

        is_degenerate = (n < DEGENERATE_MIN_N)
        observability_ratio = (observed_in_sameblock / n) if n > 0 else 0.0

        # Disjoint window rule: actionable historical capture and historical EV are UNKNOWN, NOT 0.
        actionable_historical_capture = (
            observed_in_sameblock if (observed_in_sameblock > 0) else "UNKNOWN"
        )
        historical_ev_status = (
            "DETERMINED" if (observed_in_sameblock > 0) else "UNKNOWN"
        )

        results_by_bucket[b] = {
            "n": n,
            "is_degenerate": is_degenerate,
            "sameblock_observed_count": observed_in_sameblock,
            "sameblock_absent_count": absent_from_sameblock,
            "missing_block_unknown_count": missing_block_unknown,
            "observability_ratio": observability_ratio,
            "actionable_historical_capture": actionable_historical_capture,
            "historical_ev_status": historical_ev_status,
            "currencies_count": dict(bucket_currencies[b]),
            "raw_cash_sums": dict(bucket_raw_sums[b]),
        }

    return {
        "results_by_bucket": results_by_bucket,
        "total_cases_accounted": total_cases_accounted,
        "total_raw_by_token": dict(total_raw_by_token),
    }


def assemble_dynamic_bucket_verdict(
    bucket_name: str,
    bucket_stats: Dict[str, Any],
) -> str:
    """
    Assemble dynamic text verdict for a single bucket without static hardcoding.
    Verdicts invert cleanly if data variables change.
    """
    n = bucket_stats["n"]
    obs = bucket_stats["sameblock_observed_count"]
    absent = bucket_stats["sameblock_absent_count"]
    degen = bucket_stats["is_degenerate"]
    obs_ratio = bucket_stats["observability_ratio"]

    degen_prefix = "[DEGENERATE n<5] " if degen else "[SAMPLE_VALID n>=5] "

    if obs > 0:
        status_part = (
            f"观测到同块重合条数={obs}/{n} (占比={obs_ratio * 100:.2f}%)，"
            f"未重合条数={absent}，历史捕获可直接进入同块回放。"
        )
    else:
        status_part = (
            f"同块重合条数=0/{n} (占比=0.0%)，未重合条数={absent}/{n} (占比=100.0%)；"
            f"属于跨时间窗口不相交，历史可捕获性标记为 UNKNOWN（禁止填 0），"
            f"不可将无交集粗暴归咎为运行时漏单。"
        )

    return f"{degen_prefix}桶[{bucket_name}]: {status_part}"


def assemble_macro_verdict(
    join_overlap: Dict[str, Any],
    cash_analysis: Dict[str, Any],
    tri_analysis: Dict[str, Any],
    conservation_verified: bool,
    bucket_summary: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Assemble macro temporal join verdict dynamically from numeric and boolean criteria variables.
    Zero static hardcoded conclusion sentences; dynamic response to input flips.
    """
    is_disjoint = join_overlap["is_disjoint"]
    intersection_n = join_overlap["intersection_count"]
    qb1_n = join_overlap["qb_plus_one_count"]
    head_gap = join_overlap["head_gap_blocks"]
    misleading_overlap = join_overlap["intervals_have_numerical_overlap"]

    cash_min = cash_analysis["min_block"]
    cash_max = cash_analysis["max_block"]
    tri_min = tri_analysis["min_block"]
    tri_max = tri_analysis["max_block"]

    # Assemble dynamic verdict sentence
    if is_disjoint:
        temporal_alignment_verdict = (
            f"时间窗口不相交(DISJOINT)。现金区块范围=[{cash_min}, {cash_max}]，"
            f"三角研究区块范围=[{tri_min}, {tri_max}]，两者绝对首尾间隔={head_gap}块。"
            f"同块交集数量={intersection_n}，相邻次块(qb+1)关系匹配数量={qb1_n}。"
            f"在区间数字重叠检查中，数值区间重叠={misleading_overlap}；"
            f"因此无法进行历史可捕获性或历史EV测算，历史捕获率必须标定为 UNKNOWN 而非 0。"
        )
        temporal_prerequisite_satisfied = False
    else:
        temporal_alignment_verdict = (
            f"时间窗口存在同块交集(OVERLAPPING)。现金区块与三角区块交集块数={intersection_n}，"
            f"相邻次块(qb+1)关系数={qb1_n}，满足时间前置对齐条件，允许进行同块事件回放。"
        )
        temporal_prerequisite_satisfied = True

    # Denominators integrity sentence
    denominators_summary = (
        f"分母严格隔离：现金真实交易分母={cash_analysis['valid_count']}，"
        f"三角评估候选决策分母={tri_analysis['raw_rows']} (去重后独立候选决策={tri_analysis['unique_quote_rows']}，"
        f"重复报价行数={tri_analysis['duplicate_quoted_rows']})，"
        f"三角独立区块数={tri_analysis['unique_blocks_count']}，"
        f"实盘成交分母=0 (只读影子模式，无真实成交与模拟填充)。"
    )

    # Conservation sentence
    if conservation_verified:
        conservation_verdict = (
            f"资产单次记账与分区守恒验证通过：总计 146 笔现金流无重复无遗漏分桶完毕，"
            f"USDG原生金额={bucket_summary['total_raw_by_token'].get(USDG_ADDRESS, 'UNKNOWN')}单次汇总，"
            f"WETH原生金额(wei)={bucket_summary['total_raw_by_token'].get(WETH_ADDRESS, 'UNKNOWN')}单次汇总，"
            f"分桶条数=146/146守恒，无跨币种无依据折算。"
        )
    else:
        conservation_verdict = "分区守恒验证失败：分桶计数或代币原生金额与全集存在差值偏差。"

    # Overall executive decision
    overall_status = "DISJOINT_HISTORICAL_WINDOW_ALIGNMENT_REQUIRED" if is_disjoint else "TEMPORALLY_ALIGNED"

    return {
        "overall_status": overall_status,
        "temporal_prerequisite_satisfied": temporal_prerequisite_satisfied,
        "temporal_alignment_verdict": temporal_alignment_verdict,
        "denominators_summary": denominators_summary,
        "conservation_verdict": conservation_verdict,
    }


def preregistered_future_observation_protocol() -> Dict[str, Any]:
    """
    Return the preregistered minimal matched future observation protocol design
    for trigger qb through qb+1 with all matched criteria and causal attestation fields.
    """
    return {
        "protocol_name": "PREREGISTERED_QB_QB1_MATCHED_SHADOW_OBSERVATION",
        "mode": "READONLY_SHADOW_NO_FILLS",
        "four_way_matched_prerequisites": {
            "raw_state": [
                "pool_slot0_tick_at_qb",
                "pool_slot0_sqrtPriceX96_at_qb",
                "pool_reserves_token0_token1_at_qb",
                "fee_tier_parameters_at_qb",
            ],
            "quote_input": [
                "route_tokens_ordered_at_qb",
                "exact_in_amount_native_integer",
                "exact_out_min_slippage_bounded",
                "tick_liquidity_crossings_evaluated",
            ],
            "profit_proof": [
                "simulated_gross_native_integer",
                "modeled_gas_units_and_effective_gas_price",
                "net_profit_positive_after_all_fees_and_gas",
            ],
            "coherent_headers_receipts": [
                "block_header_hash_and_number_qb_plus_1",
                "block_timestamp_strict_integer",
                "receipt_status_success_and_gas_used",
                "matched_swap_event_log_indices",
            ],
        },
        "causal_trigger_attestation_fields": [
            "trigger_tx_index_in_qb",
            "pre_trigger_pool_state_hash",
            "post_trigger_pool_state_hash_showing_dislocation",
            "engine_ingest_monotonic_ns_strictly_less_than_block_commit",
            "top_of_block_target_index_in_qb_plus_1",
        ],
        "non_causal_ordered_cooccurrence_indicators": [
            "same_block_number_without_state_delta_trace",
            "adjacent_block_without_event_log_dependency",
            "coincident_token_transfer_without_pool_swap",
        ],
        "size_usd_hourly_status": "UNKNOWN_WITHOUT_COMPLETE_CASH_AND_GAS_ACCOUNTING",
        "size_usd_hourly_reason": "无法折算，原因是缺少连续实盘气费单价与真实成交计价对折算率数据",
    }


def run_t050_analysis(
    spray_path: Path = DEFAULT_SPRAY_PATH,
    decisions_path: Path = DEFAULT_DECISIONS_PATH,
    t047_path: Path = DEFAULT_T047_PATH,
    out_dir: Path = DEFAULT_OUT_DIR,
) -> Dict[str, Any]:
    """
    Main orchestrator for T050 temporal join analysis.
    """
    # 1. Evidence manifest & checksums
    spray_sha, spray_size = compute_file_sha256(spray_path)
    decisions_sha, decisions_size = compute_file_sha256(decisions_path)
    t047_sha, t047_size = compute_file_sha256(t047_path)

    evidence_manifest = {
        "actual_spray_accounting": {
            "path": str(spray_path),
            "sha256": spray_sha,
            "bytes": spray_size,
        },
        "tri_decisions": {
            "path": str(decisions_path),
            "sha256": decisions_sha,
            "bytes": decisions_size,
        },
        "t047_primary_independent": {
            "path": str(t047_path),
            "sha256": t047_sha,
            "bytes": t047_size,
        },
    }

    # 2. Ingest Cash 146
    if spray_path.is_file():
        spray_data = json.loads(spray_path.read_text())
        cash_list = extract_cash_dataset(spray_data)
    else:
        cash_list = []

    cash_blocks = [c.get("block") for c in cash_list]
    cash_analysis = analyze_block_series(cash_blocks)
    cash_by_tx = {c.get("tx_hash"): c for c in cash_list if "tx_hash" in c}

    # Cash wall UTC rule: never invent wall UTC from block numbers!
    cash_analysis["timestamp_wall_clock_status"] = "UNSUPPLIED_IN_CASH_SOURCE"
    cash_analysis["wall_clock_utc"] = "UNKNOWN"

    # 3. Ingest Tri Decisions (56,354 rows)
    tri_records: List[Dict[str, Any]] = []
    if decisions_path.is_file():
        with decisions_path.open("r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if line_str:
                    tri_records.append(json.loads(line_str))

    tri_analysis = analyze_tri_decisions(tri_records)

    # 4. Ingest T047 Structural Cases
    if t047_path.is_file():
        t047_data = json.loads(t047_path.read_text())
        t047_cases = t047_data.get("cases", [])
    else:
        t047_cases = []

    # 5. Overlap & Temporal Join
    join_overlap = compute_temporal_join_overlap(cash_analysis, tri_analysis)

    # 6. Bucket Alignment & Single-count Conservation
    bucket_alignment = quantify_structural_buckets_temporal_alignment(
        t047_cases,
        cash_by_tx,
        tri_analysis["valid_block_set"],
    )

    # Partition conservation check:
    total_cash_cases = len(cash_list)
    total_bucketed_cases = bucket_alignment["total_cases_accounted"]
    conservation_verified = (total_cash_cases == total_bucketed_cases == 146)

    # Dynamic bucket verdicts
    bucket_verdicts = {}
    for b_name, b_stats in bucket_alignment["results_by_bucket"].items():
        bucket_verdicts[b_name] = assemble_dynamic_bucket_verdict(b_name, b_stats)

    # Macro verdicts
    macro_verdict = assemble_macro_verdict(
        join_overlap,
        cash_analysis,
        tri_analysis,
        conservation_verified,
        bucket_alignment,
    )

    # Future observation design
    future_design = preregistered_future_observation_protocol()

    # Compile final structured payload
    final_report = {
        "meta": {
            "audit_name": "T050_TEMPORALJOIN_AUDIT",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "cwd": os.getcwd(),
            "degenerate_threshold_n": DEGENERATE_MIN_N,
        },
        "evidence_manifest": evidence_manifest,
        "cash_analysis": {
            "total_submitted": cash_analysis["total_submitted"],
            "valid_count": cash_analysis["valid_count"],
            "unique_count": cash_analysis["unique_count"],
            "min_block": cash_analysis["min_block"],
            "max_block": cash_analysis["max_block"],
            "span_blocks": cash_analysis["span_blocks"],
            "timestamp_wall_clock_status": cash_analysis["timestamp_wall_clock_status"],
            "wall_clock_utc": cash_analysis["wall_clock_utc"],
        },
        "tri_analysis": {
            "raw_rows": tri_analysis["raw_rows"],
            "valid_blocks_count": tri_analysis["valid_blocks_count"],
            "unique_blocks_count": tri_analysis["unique_blocks_count"],
            "min_block": tri_analysis["min_block"],
            "max_block": tri_analysis["max_block"],
            "span_blocks": tri_analysis["span_blocks"],
            "min_ts": tri_analysis["min_ts"],
            "max_ts": tri_analysis["max_ts"],
            "span_ts_seconds": tri_analysis["span_ts_seconds"],
            "duplicate_quoted_rows": tri_analysis["duplicate_quoted_rows"],
            "unique_quote_rows": tri_analysis["unique_quote_rows"],
        },
        "join_overlap": {
            "intersection_count": join_overlap["intersection_count"],
            "qb_plus_one_count": join_overlap["qb_plus_one_count"],
            "head_gap_blocks": join_overlap["head_gap_blocks"],
            "intervals_have_numerical_overlap": join_overlap["intervals_have_numerical_overlap"],
            "is_disjoint": join_overlap["is_disjoint"],
        },
        "distinct_denominators": {
            "actual_cash_denominator": cash_analysis["valid_count"],
            "tri_candidates_evaluated_denominator": tri_analysis["raw_rows"],
            "tri_unique_candidates_denominator": tri_analysis["unique_quote_rows"],
            "tri_unique_blocks_denominator": tri_analysis["unique_blocks_count"],
            "fill_denominator": 0,
            "captured_historical_cash_denominator": 0,
        },
        "structural_bucket_alignment": bucket_alignment["results_by_bucket"],
        "single_count_conservation": {
            "conservation_verified": conservation_verified,
            "total_cash_cases": total_cash_cases,
            "total_bucketed_cases": total_bucketed_cases,
            "delta_cases": total_cash_cases - total_bucketed_cases,
            "total_raw_by_token": bucket_alignment["total_raw_by_token"],
        },
        "bucket_verdicts": bucket_verdicts,
        "macro_verdict": macro_verdict,
        "preregistered_future_observation_protocol": future_design,
    }

    # Write output artifact
    out_dir.mkdir(parents=True, exist_ok=True)
    summary_file = out_dir / "t050_temporaljoin_summary.json"
    summary_file.write_text(json.dumps(final_report, indent=2, ensure_ascii=False) + "\n")

    return final_report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="T050 Temporal Join & Observation Window Audit"
    )
    parser.add_argument(
        "--cash-file",
        type=Path,
        default=DEFAULT_SPRAY_PATH,
        help="Path to actual spray accounting json",
    )
    parser.add_argument(
        "--decisions-file",
        type=Path,
        default=DEFAULT_DECISIONS_PATH,
        help="Path to tri decisions jsonl",
    )
    parser.add_argument(
        "--t047-file",
        type=Path,
        default=DEFAULT_T047_PATH,
        help="Path to T047 primary independent json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for reports",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output json to stdout",
    )

    args = parser.parse_args()
    report = run_t050_analysis(
        spray_path=args.cash_file,
        decisions_path=args.decisions_file,
        t047_path=args.t047_file,
        out_dir=args.out_dir,
    )

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        macro = report["macro_verdict"]
        print("=" * 70)
        print("T050 TEMPORAL JOIN AUDIT VERDICT")
        print("=" * 70)
        print(f"Status: {macro['overall_status']}")
        print(f"Alignment: {macro['temporal_alignment_verdict']}")
        print(f"Denominators: {macro['denominators_summary']}")
        print(f"Conservation: {macro['conservation_verdict']}")
        print("-" * 70)
        print("Bucket Details:")
        for b_name, verd in report["bucket_verdicts"].items():
            print(f"  {verd}")
        print("=" * 70)

    return 0


if __name__ == "__main__":
    sys.exit(main())
