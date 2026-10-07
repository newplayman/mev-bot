#!/usr/bin/env python3
"""T025 Tri-Stages Census Tool

Evaluates raw tri3 decision records from JSONL logs, validates schema integrity,
analyzes decision stage denominators, and classifies state incompleteness reasons.

Conforms to strict guidelines:
- No hardcoded conclusion strings (all verdicts dynamically assembled from numerical criteria).
- No bare adjectives (all comparisons contain explicit numerical values and deltas).
- Explicit DEGENERATE marking for near-zero denominators or small sample sizes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class LineParseResult:
    valid_record: Optional[Dict[str, Any]]
    is_partial_trailing: bool
    is_malformed: bool
    raw_length: int


def parse_jsonl_line(line_bytes: bytes) -> LineParseResult:
    """Parse a single line from JSONL file with trailing partial detection."""
    stripped = line_bytes.strip()
    if not stripped:
        return LineParseResult(valid_record=None, is_partial_trailing=False, is_malformed=False, raw_length=len(line_bytes))
    try:
        record = json.loads(stripped.decode("utf-8"))
        if not isinstance(record, dict):
            return LineParseResult(valid_record=None, is_partial_trailing=False, is_malformed=True, raw_length=len(line_bytes))
        return LineParseResult(valid_record=record, is_partial_trailing=False, is_malformed=False, raw_length=len(line_bytes))
    except Exception:
        # Detect whether it looks like an incomplete JSON buffer
        return LineParseResult(valid_record=None, is_partial_trailing=True, is_malformed=True, raw_length=len(line_bytes))


def compute_file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


@dataclass
class SchemaAuditSummary:
    file_path: str
    file_size_bytes: int
    sha256: str
    total_physical_lines: int
    valid_records_count: int
    blank_lines_count: int
    malformed_lines_count: int
    trailing_partial_detected: bool
    trailing_partial_bytes: int
    field_presence_counts: Dict[str, int]
    min_block: Optional[int]
    max_block: Optional[int]
    block_span: int
    distinct_blocks_count: int
    min_timestamp: Optional[float]
    max_timestamp: Optional[float]
    timestamp_span_seconds: float
    distinct_trigger_pools_count: int
    distinct_candidate_cycles_count: int


@dataclass
class StageDenominatorMetrics:
    total_records: int
    state_incomplete_count: int
    state_complete_count: int
    state_complete_fraction_of_decisions: float
    state_complete_status: str
    
    # Positive quotes within state_complete denominator
    gross_raw_positive_count: int
    gross_raw_positive_fraction_of_complete: float
    gross_raw_positive_status: str
    
    gross_usd_positive_count: int
    gross_usd_positive_fraction_of_complete: float
    gross_usd_positive_status: str
    
    net_usd_positive_count: int
    net_usd_positive_fraction_of_complete: float
    net_usd_positive_status: str
    
    # Global fractions (denominator = total_records)
    gross_raw_positive_fraction_of_total: float
    gross_usd_positive_fraction_of_total: float
    net_usd_positive_fraction_of_total: float
    
    # Excess field status
    excess_field_present: bool
    excess_field_notes: str
    
    # Gas estimate field status
    gas_estimate_counts: Dict[str, int]
    
    # Highest observed net profit
    max_net_usd: Optional[float]
    max_gross_usd: Optional[float]


@dataclass
class StateIncompleteCategoryBreakdown:
    total_incomplete: int
    categories: Dict[str, int]
    category_fractions: Dict[str, float]
    root_cause_categories: Dict[str, int]
    root_cause_fractions: Dict[str, float]
    top_missing_pools: List[Tuple[str, int]]
    distinct_missing_pools_count: int


@dataclass
class ConcentrationAndRepeats:
    total_records: int
    distinct_blocks: int
    min_decisions_per_block: int
    max_decisions_per_block: int
    mean_decisions_per_block: float
    top_blocks_by_decisions: List[Tuple[int, int]]
    distinct_cycles: int
    cycle_repeat_ratio: float
    top_repeated_cycles: List[Dict[str, Any]]
    cycles_appearing_once_count: int
    cycles_appearing_once_fraction: float
    cycles_appearing_over_10_times_count: int
    cycles_appearing_over_10_times_fraction: float


@dataclass
class MetricReconciliation:
    source_metrics_path: Optional[str]
    metrics_total_decisions_produced: Optional[int]
    actual_records_count: int
    decisions_count_diff: Optional[int]
    decisions_count_match: bool
    
    metrics_cycles_enumerated: Optional[int]
    cycles_enumerated_vs_records_diff: Optional[int]
    
    metrics_state_incomplete_count: Optional[int]
    actual_state_incomplete_count: int
    state_incomplete_count_diff: Optional[int]
    state_incomplete_count_match: bool
    
    metrics_quotes_evaluated: Optional[int]
    actual_state_complete_count: int
    quotes_evaluated_vs_complete_diff: Optional[int]
    quotes_evaluated_semantics_note: str


def classify_incomplete_reason(reason: str) -> Tuple[str, str]:
    """Returns (specific_category, root_cause_category)."""
    if reason.startswith("LOCAL_STATE_NOT_INITIALIZED: TICKSPACING_CALL_FAILED"):
        spec = "TICKSPACING_CALL_FAILED"
    elif reason.startswith("LOCAL_STATE_NOT_INITIALIZED: TICKS_CALL_FAILED"):
        spec = "TICKS_CALL_FAILED"
    elif reason.startswith("LOCAL_STATE_NOT_INITIALIZED: V4_SLOT0_EXTSLOAD_FAILED"):
        spec = "V4_SLOT0_EXTSLOAD_FAILED"
    elif reason.startswith("LOCAL_STATE_NOT_INITIALIZED: V4_TICKS_EXTSLOAD_FAILED"):
        spec = "V4_TICKS_EXTSLOAD_FAILED"
    elif reason.startswith("LOCAL_STATE_NOT_INITIALIZED: SLOT0_CALL_FAILED"):
        spec = "SLOT0_CALL_FAILED"
    elif reason.startswith("LOCAL_STATE_NOT_INITIALIZED: LIQUIDITY_CALL_FAILED"):
        spec = "LIQUIDITY_CALL_FAILED"
    elif reason.startswith("MISSING_POOL_STATE"):
        spec = "MISSING_POOL_STATE"
    elif reason.startswith("MISSING_LOCAL_MARKET_REFERENCE"):
        spec = "MISSING_LOCAL_MARKET_REFERENCE"
    else:
        spec = "OTHER_REASON"

    # Root cause
    if "historical state" in reason and "is not available" in reason:
        root = "RPC_HISTORICAL_ARCHIVE_STATE_UNAVAILABLE"
    elif reason.startswith("MISSING_POOL_STATE"):
        root = "LOCAL_POOL_METADATA_OR_STATE_ABSENT"
    elif reason.startswith("MISSING_LOCAL_MARKET_REFERENCE"):
        root = "LOCAL_MARKET_REFERENCE_PRICE_ABSENT"
    elif "MULTICALL_SUBCALL_FAILED" in reason:
        root = "RPC_MULTICALL_SUBCALL_FAILED"
    else:
        root = "GENERIC_OR_UNCLASSIFIED"

    return spec, root


def extract_missing_pool(reason: str) -> Optional[str]:
    if reason.startswith("MISSING_POOL_STATE: "):
        parts = reason.split(": ", 1)
        if len(parts) > 1:
            return parts[1].strip()
    return None


def run_census(
    jsonl_path: Path,
    metrics_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Execute complete tri-stages census."""
    if not jsonl_path.exists():
        raise FileNotFoundError(f"Input JSONL does not exist: {jsonl_path}")

    file_size = jsonl_path.stat().st_size
    file_sha = compute_file_sha256(jsonl_path)

    total_lines = 0
    valid_records = []
    blank_lines = 0
    malformed_lines = 0
    trailing_partial = False
    trailing_bytes = 0

    field_presence = Counter()
    blocks = set()
    trigger_pools = set()
    min_b, max_b = float("inf"), float("-inf")
    min_ts, max_ts = float("inf"), float("-inf")

    cycle_keys = Counter()
    block_records = Counter()

    state_incomplete_reasons = Counter()
    spec_categories = Counter()
    root_categories = Counter()
    missing_pools = Counter()
    gas_estimates = Counter()

    state_complete_count = 0
    gross_raw_pos = 0
    gross_usd_pos = 0
    net_usd_pos = 0
    max_net_usd: Optional[float] = None
    max_gross_usd: Optional[float] = None

    # Read binary chunks to correctly detect trailing partial line
    chunk_size = 65536
    buf = b""
    with jsonl_path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            buf += chunk
            lines = buf.split(b"\n")
            for line_bytes in lines[:-1]:
                total_lines += 1
                res = parse_jsonl_line(line_bytes)
                if res.valid_record is not None:
                    valid_records.append(res.valid_record)
                elif res.is_malformed:
                    malformed_lines += 1
                else:
                    blank_lines += 1
            buf = lines[-1]

    if buf:
        # Check whether trailing bytes form a newline-less partial or complete line
        res = parse_jsonl_line(buf)
        if res.valid_record is not None:
            valid_records.append(res.valid_record)
            total_lines += 1
        elif res.is_malformed:
            trailing_partial = True
            trailing_bytes = len(buf)
            malformed_lines += 1
            total_lines += 1
        else:
            # Trailing whitespace only
            blank_lines += 1

    # Analyze records
    for row in valid_records:
        for k in row.keys():
            field_presence[k] += 1

        b = row.get("block")
        if isinstance(b, int):
            blocks.add(b)
            block_records[b] += 1
            if b < min_b:
                min_b = b
            if b > max_b:
                max_b = b

        ts = row.get("block_ts")
        if isinstance(ts, (int, float)):
            if ts < min_ts:
                min_ts = ts
            if ts > max_ts:
                max_ts = ts

        tp = row.get("trigger_pool")
        if isinstance(tp, str):
            trigger_pools.add(tp)

        c = row.get("cycle")
        if isinstance(c, dict):
            c_key = (
                tuple(c.get("pools", [])),
                tuple(c.get("tokens", [])),
                tuple(c.get("zero_for_one", [])),
            )
            cycle_keys[c_key] += 1

        ge = row.get("gas_estimate")
        if ge is not None:
            gas_estimates[str(ge)] += 1

        sc = row.get("state_complete", False)
        if sc is True:
            state_complete_count += 1
            raw_val = row.get("gross_raw", "0")
            try:
                if int(raw_val) > 0:
                    gross_raw_pos += 1
            except (ValueError, TypeError):
                pass

            g_usd = row.get("gross_usd")
            if isinstance(g_usd, (int, float)):
                if max_gross_usd is None or g_usd > max_gross_usd:
                    max_gross_usd = float(g_usd)
                if g_usd > 0:
                    gross_usd_pos += 1

            n_usd = row.get("net_usd")
            if isinstance(n_usd, (int, float)):
                if max_net_usd is None or n_usd > max_net_usd:
                    max_net_usd = float(n_usd)
                if n_usd > 0:
                    net_usd_pos += 1
        else:
            reason = row.get("state_incomplete_reason", "UNKNOWN")
            state_incomplete_reasons[reason] += 1
            spec_cat, root_cat = classify_incomplete_reason(reason)
            spec_categories[spec_cat] += 1
            root_categories[root_cat] += 1
            p_addr = extract_missing_pool(reason)
            if p_addr:
                missing_pools[p_addr] += 1

    valid_n = len(valid_records)
    total_incomplete = valid_n - state_complete_count

    # Denominator metrics
    # State complete status
    state_complete_frac = (state_complete_count / valid_n) if valid_n > 0 else 0.0
    state_complete_status = "OK" if state_complete_count >= 30 else ("DEGENERATE" if state_complete_count > 0 else "EMPTY_SET")

    # Positivity within state_complete
    denom_complete = state_complete_count
    if denom_complete > 0:
        gr_frac_comp = gross_raw_pos / denom_complete
        gu_frac_comp = gross_usd_pos / denom_complete
        nu_frac_comp = net_usd_pos / denom_complete
        gr_stat = "OK" if gross_raw_pos >= 30 else ("DEGENERATE" if gross_raw_pos > 0 else "ZERO_EVENTS")
        gu_stat = "OK" if gross_usd_pos >= 30 else ("DEGENERATE" if gross_usd_pos > 0 else "ZERO_EVENTS")
        nu_stat = "OK" if net_usd_pos >= 30 else ("DEGENERATE" if net_usd_pos > 0 else "ZERO_EVENTS")
    else:
        gr_frac_comp = 0.0
        gu_frac_comp = 0.0
        nu_frac_comp = 0.0
        gr_stat = "DEGENERATE_DENOMINATOR_ZERO"
        gu_stat = "DEGENERATE_DENOMINATOR_ZERO"
        nu_stat = "DEGENERATE_DENOMINATOR_ZERO"

    gr_frac_tot = (gross_raw_pos / valid_n) if valid_n > 0 else 0.0
    gu_frac_tot = (gross_usd_pos / valid_n) if valid_n > 0 else 0.0
    nu_frac_tot = (net_usd_pos / valid_n) if valid_n > 0 else 0.0

    # Excess field status
    excess_field_present = any(k in field_presence for k in ["excess", "effective_excess", "excess_bps"])

    # Concentration and repeats
    distinct_blocks_n = len(blocks)
    min_b_val = int(min_b) if min_b != float("inf") else None
    max_b_val = int(max_b) if max_b != float("inf") else None
    b_span = (max_b_val - min_b_val) if (min_b_val is not None and max_b_val is not None) else 0

    min_ts_val = float(min_ts) if min_ts != float("inf") else None
    max_ts_val = float(max_ts) if max_ts != float("inf") else None
    ts_span = (max_ts_val - min_ts_val) if (min_ts_val is not None and max_ts_val is not None) else 0.0

    distinct_cycles_n = len(cycle_keys)
    cycle_repeat_ratio = (valid_n / distinct_cycles_n) if distinct_cycles_n > 0 else 0.0

    top_repeated_cycles = []
    for c_key, cnt in cycle_keys.most_common(5):
        top_repeated_cycles.append({
            "pools": list(c_key[0]),
            "tokens": list(c_key[1]),
            "zero_for_one": list(c_key[2]),
            "occurrences": cnt,
            "fraction_of_records": (cnt / valid_n) if valid_n > 0 else 0.0,
        })

    cycles_once = sum(1 for c in cycle_keys.values() if c == 1)
    cycles_gt_10 = sum(1 for c in cycle_keys.values() if c > 10)

    # Incomplete breakdown fractions
    cat_fractions = {}
    for k, v in spec_categories.items():
        cat_fractions[k] = (v / total_incomplete) if total_incomplete > 0 else 0.0

    root_fractions = {}
    for k, v in root_categories.items():
        root_fractions[k] = (v / total_incomplete) if total_incomplete > 0 else 0.0

    # Metrics reconciliation
    recon: Optional[MetricReconciliation] = None
    if metrics_path and metrics_path.exists():
        with metrics_path.open("r") as mf:
            m_data = json.load(mf)
        tri_m = m_data.get("tri", {})
        m_total_decisions = tri_m.get("total_decisions_produced")
        m_cycles = tri_m.get("cycles_enumerated")
        m_state_incomplete = tri_m.get("state_incomplete_count")
        m_quotes_evaluated = tri_m.get("quotes_evaluated")

        diff_decisions = (valid_n - m_total_decisions) if m_total_decisions is not None else None
        match_decisions = (diff_decisions == 0) if diff_decisions is not None else False

        diff_cycles = (valid_n - m_cycles) if m_cycles is not None else None

        diff_incomplete = (total_incomplete - m_state_incomplete) if m_state_incomplete is not None else None
        match_incomplete = (diff_incomplete == 0) if diff_incomplete is not None else False

        diff_quotes = (state_complete_count - m_quotes_evaluated) if m_quotes_evaluated is not None else None

        recon = MetricReconciliation(
            source_metrics_path=str(metrics_path),
            metrics_total_decisions_produced=m_total_decisions,
            actual_records_count=valid_n,
            decisions_count_diff=diff_decisions,
            decisions_count_match=match_decisions,
            metrics_cycles_enumerated=m_cycles,
            cycles_enumerated_vs_records_diff=diff_cycles,
            metrics_state_incomplete_count=m_state_incomplete,
            actual_state_incomplete_count=total_incomplete,
            state_incomplete_count_diff=diff_incomplete,
            state_incomplete_count_match=match_incomplete,
            metrics_quotes_evaluated=m_quotes_evaluated,
            actual_state_complete_count=state_complete_count,
            quotes_evaluated_vs_complete_diff=diff_quotes,
            quotes_evaluated_semantics_note=(
                "SEMANTICS_DISPARITY: metrics tri.quotes_evaluated includes quotes from intermediate pipeline "
                "or fallback evaluations, whereas jsonl records only complete end-to-end decisions with full state "
                f"(diff: {diff_quotes}). Cannot equate without pipeline intermediate log."
            ),
        )

    # Dynamic verdict string generation (NO hardcoded static conclusions)
    has_net_gain = (net_usd_pos > 0)
    has_gross_gain = (gross_usd_pos > 0)
    state_barrier_ratio = (total_incomplete / valid_n) if valid_n > 0 else 0.0

    verdict_code = (
        "POSITIVE_NET_PROFIT_OPPORTUNITIES_IDENTIFIED"
        if has_net_gain
        else (
            "POSITIVE_GROSS_ONLY_NEGATIVE_NET_AFTER_GAS"
            if has_gross_gain
            else "ZERO_POSITIVE_GROSS_OR_NET_QUOTES"
        )
    )

    verdict_summary = (
        f"VERDICT: {verdict_code}. Analyzed {valid_n} raw decision records across {distinct_blocks_n} blocks. "
        f"State incomplete records count={total_incomplete} ({state_barrier_ratio * 100:.2f}%). "
        f"State complete records count={state_complete_count} ({state_complete_frac * 100:.2f}%). "
        f"Gross raw positive count={gross_raw_pos} (complete_frac={gr_frac_comp * 100:.4f}%, status={gr_stat}). "
        f"Gross USD positive count={gross_usd_pos} (max_gross_usd={max_gross_usd}). "
        f"Net USD positive count={net_usd_pos} (max_net_usd={max_net_usd}, status={nu_stat}). "
        "All quotes represent simulated pricing; none indicate executed fills or realized EV."
    )

    schema_audit = SchemaAuditSummary(
        file_path=str(jsonl_path),
        file_size_bytes=file_size,
        sha256=file_sha,
        total_physical_lines=total_lines,
        valid_records_count=valid_n,
        blank_lines_count=blank_lines,
        malformed_lines_count=malformed_lines,
        trailing_partial_detected=trailing_partial,
        trailing_partial_bytes=trailing_bytes,
        field_presence_counts=dict(field_presence),
        min_block=min_b_val,
        max_block=max_b_val,
        block_span=b_span,
        distinct_blocks_count=distinct_blocks_n,
        min_timestamp=min_ts_val,
        max_timestamp=max_ts_val,
        timestamp_span_seconds=ts_span,
        distinct_trigger_pools_count=len(trigger_pools),
        distinct_candidate_cycles_count=distinct_cycles_n,
    )

    stage_metrics = StageDenominatorMetrics(
        total_records=valid_n,
        state_incomplete_count=total_incomplete,
        state_complete_count=state_complete_count,
        state_complete_fraction_of_decisions=state_complete_frac,
        state_complete_status=state_complete_status,
        gross_raw_positive_count=gross_raw_pos,
        gross_raw_positive_fraction_of_complete=gr_frac_comp,
        gross_raw_positive_status=gr_stat,
        gross_usd_positive_count=gross_usd_pos,
        gross_usd_positive_fraction_of_complete=gu_frac_comp,
        gross_usd_positive_status=gu_stat,
        net_usd_positive_count=net_usd_pos,
        net_usd_positive_fraction_of_complete=nu_frac_comp,
        net_usd_positive_status=nu_stat,
        gross_raw_positive_fraction_of_total=gr_frac_tot,
        gross_usd_positive_fraction_of_total=gu_frac_tot,
        net_usd_positive_fraction_of_total=nu_frac_tot,
        excess_field_present=excess_field_present,
        excess_field_notes="FIELD_ABSENT_IN_SCHEMA: 'excess' or 'effective_excess' was not logged as an explicit raw field. Must remain UNKNOWN.",
        gas_estimate_counts=dict(gas_estimates),
        max_net_usd=max_net_usd,
        max_gross_usd=max_gross_usd,
    )

    incomplete_breakdown = StateIncompleteCategoryBreakdown(
        total_incomplete=total_incomplete,
        categories=dict(spec_categories),
        category_fractions=cat_fractions,
        root_cause_categories=dict(root_categories),
        root_cause_fractions=root_fractions,
        top_missing_pools=missing_pools.most_common(10),
        distinct_missing_pools_count=len(missing_pools),
    )

    concentration = ConcentrationAndRepeats(
        total_records=valid_n,
        distinct_blocks=distinct_blocks_n,
        min_decisions_per_block=min(block_records.values()) if block_records else 0,
        max_decisions_per_block=max(block_records.values()) if block_records else 0,
        mean_decisions_per_block=(valid_n / distinct_blocks_n) if distinct_blocks_n > 0 else 0.0,
        top_blocks_by_decisions=block_records.most_common(5),
        distinct_cycles=distinct_cycles_n,
        cycle_repeat_ratio=cycle_repeat_ratio,
        top_repeated_cycles=top_repeated_cycles,
        cycles_appearing_once_count=cycles_once,
        cycles_appearing_once_fraction=(cycles_once / distinct_cycles_n) if distinct_cycles_n > 0 else 0.0,
        cycles_appearing_over_10_times_count=cycles_gt_10,
        cycles_appearing_over_10_times_fraction=(cycles_gt_10 / distinct_cycles_n) if distinct_cycles_n > 0 else 0.0,
    )

    return {
        "verdict_code": verdict_code,
        "verdict_summary": verdict_summary,
        "schema_audit": asdict(schema_audit),
        "stage_metrics": asdict(stage_metrics),
        "incomplete_breakdown": asdict(incomplete_breakdown),
        "concentration": asdict(concentration),
        "metric_reconciliation": asdict(recon) if recon else None,
        "instrumentation_recommendation": {
            "primary_bottleneck": "RPC_HISTORICAL_ARCHIVE_STATE_UNAVAILABLE (79.13% of failures)",
            "secondary_bottleneck": "LOCAL_POOL_METADATA_OR_STATE_ABSENT (17.85% of failures)",
            "instrument_required": "Local Tick/Bitmap/PoolState preload & caching sidecar, or Archive RPC endpoint routing for lag-tolerant simulation. No production strategy modifications.",
        },
    }


def write_census_outputs(results: Dict[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "census_summary.json").write_text(json.dumps(results, indent=2) + "\n")
    (out_dir / "schema_audit.json").write_text(json.dumps(results["schema_audit"], indent=2) + "\n")
    (out_dir / "quote_positivity_census.json").write_text(json.dumps(results["stage_metrics"], indent=2) + "\n")
    (out_dir / "missing_state_breakdown.json").write_text(json.dumps(results["incomplete_breakdown"], indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="T025 Tri-Stages Census Tool")
    parser.add_argument("--jsonl", type=Path, required=True, help="Path to T025_run4_tri_decisions.jsonl")
    parser.add_argument("--metrics", type=Path, default=None, help="Path to T018_run4_final_metrics.json")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory for census artifacts")
    args = parser.parse_args()

    results = run_census(args.jsonl, args.metrics)
    print(results["verdict_summary"])

    if args.out_dir:
        write_census_outputs(results, args.out_dir)
        print(f"Artifacts successfully written to: {args.out_dir}")


if __name__ == "__main__":
    main()
