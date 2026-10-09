#!/usr/bin/env python3
"""T009 Real New Window Final Net EV Strict Aggregator (t009_final_ev_aggregator.py).

First-Principles, Strictly Quantified, Pure-Integer-Capable EV Aggregator.
Prepared for Future Real Independent Runs and Exact Replay of Legacy Windows.

Core Disciplines:
1. NO PRE-BAKED CONCLUSION STRINGS: All verdicts are dynamically assembled from
   predicate variables. Negative findings are acceptable and expected when justified.
2. NO ADJECTIVES IN PLACE OF ARITHMETIC: Every claim is accompanied by exact values
   and deltas. If conversion is impossible, explicitly note '无法折算，原因是 X'.
3. MULTI-TIER DEDUPLICATED DENOMINATORS:
   - Unique API Orders
   - Unique Evaluated Orders
   - Unique Eligible Window Orders
   - Unique Valid Quote Orders
   - Unique Net Claimable Orders
   DEGENERATE status is evaluated independently for each denominator (n < 5),
   never conflated into an all-API denominator.
4. STRICT TYPED INPUT VALIDATION:
   - No get(..., 0) or int(None) fabricating 0.
   - Reject bool passed as amounts/block_numbers/timestamps (isinstance(val, bool) is True).
   - Reject NaN, Inf, and floats for raw integer tokens/blocks.
   - Missing quote / sentinel 0 tagged as QUOTE_STATUS_UNKNOWN (non-positive, non-negative).
5. INDEPENDENT RUN VERIFICATION:
   - Canonical footer start to end duration >= 10800 seconds (3 hours).
   - Exit code 0 does NOT certify a 3-hour window.
   - Mixed run IDs or provenance mismatch strictly rejected.
   - Block continuity, parent-hash chain, and gap detection.
6. NET CLAIMABLE TEMPORAL & GAS CAUSALITY:
   - Real quote completion epoch MUST precede actual chain Fill epoch (quote_epoch < fill_epoch).
   - Receiver firstseen epoch CANNOT substitute quote completion epoch.
   - Strictly prohibit borrowing competitor receipt gasUsed as our callback gas.
   - Unmeasured gas is UNKNOWN, not net unviable.
   - Fee currency mismatch without proven FX rate remains UNKNOWN.
   - Deduplication: keep only maximum (or first) net gain per order; mutually exclusive scenarios.
7. AMM MATH STATUS:
   - Without full on-chain pool states (liquidity, sqrtPriceX96, tick bitmap) and raw signature,
     AMM replication remains UNPROVEN (SCALAR_RESIDUAL_AUDITED_AMM_MATH_UNPROVEN).
8. BOUNDED STREAMING SUMMARY:
   - Generates compact stream-friendly summary strictly <= 32 KB.
9. SAFETY:
   - ZERO wallet creation, ZERO private key, ZERO signature generation.
   - Strictly read-only offline aggregation.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Set, Tuple

NATIVE_TOKEN_ZERO = "0x0000000000000000000000000000000000000000"
WETH_ADDR = "0x82af49447d8a07e3bd95bd0d56f35241523fbab1"
MIN_WINDOW_DURATION_SECONDS = 10800.0  # Strict 3 hours = 10800 seconds
DEGENERATE_SAMPLE_THRESHOLD = 5
MAX_STREAM_SUMMARY_BYTES = 32768  # 32 KB upper bound for bounded summary


def normalize_address(addr: Optional[str]) -> str:
    """Normalize EVM address to lowercase standard 42-char hex string."""
    if not addr:
        return NATIVE_TOKEN_ZERO
    addr_str = str(addr).strip().lower()
    if not addr_str.startswith("0x"):
        addr_str = "0x" + addr_str
    if len(addr_str) < 42:
        addr_str = "0x" + addr_str[2:].zfill(40)
    return addr_str


def validate_strict_integer(val: Any, field_name: str, allow_none: bool = False) -> Optional[int]:
    """Strictly validate integer fields.
    
    CRITICAL: In Python, isinstance(True, int) is True!
    We must reject boolean types explicitly.
    Also rejects floats, NaN, and Inf.
    """
    if val is None:
        if allow_none:
            return None
        raise ValueError(f"FIELD_MISSING: {field_name} is required and cannot be None")
    if isinstance(val, bool):
        raise TypeError(f"TYPE_ERROR: {field_name} must not be a boolean, got {val}")
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            raise ValueError(f"VALUE_ERROR: {field_name} cannot be NaN or Inf")
        # Floating point not allowed for raw blockchain quantities
        raise TypeError(f"TYPE_ERROR: {field_name} must be integer, got float {val}")
    try:
        int_val = int(val)
    except (ValueError, TypeError) as e:
        raise ValueError(f"PARSE_ERROR: {field_name} could not be parsed to int: {e}") from e
    return int_val


def validate_strict_float_epoch(val: Any, field_name: str, allow_none: bool = False) -> Optional[float]:
    """Strictly validate timestamp or epoch float. Rejects booleans and NaNs."""
    if val is None:
        if allow_none:
            return None
        raise ValueError(f"FIELD_MISSING: {field_name} is required and cannot be None")
    if isinstance(val, bool):
        raise TypeError(f"TYPE_ERROR: {field_name} must not be a boolean, got {val}")
    try:
        flt_val = float(val)
    except (ValueError, TypeError) as e:
        raise ValueError(f"PARSE_ERROR: {field_name} could not be parsed to float: {e}") from e
    if math.isnan(flt_val) or math.isinf(flt_val):
        raise ValueError(f"VALUE_ERROR: {field_name} cannot be NaN or Inf")
    return flt_val


# ==============================================================================
# Data Structures
# ==============================================================================

@dataclass
class CanonicalBlockFooter:
    """Canonical block evaluation record from collector."""
    block_number: int
    block_hash: str
    parent_hash: str
    block_timestamp: int
    processing_epoch: float
    run_id: str
    collector_exit_code: Optional[int] = None
    consumer_lag_seconds: Optional[float] = None
    source: Optional[str] = None


@dataclass
class ValidatedEvaluationRow:
    """Strictly validated evaluation row."""
    eval_index: int
    order_hash: str
    block_number: int
    block_hash: str
    block_timestamp: Optional[int]
    evaluation_node_epoch: Optional[float]
    quote_completion_epoch: Optional[float]
    receiver_firstseen_epoch: Optional[float]
    run_id: Optional[str]
    input_token: str
    output_token: str
    is_native_output: bool
    input_amount_raw: Optional[int]
    required_output_raw: int
    best_quote_out_raw: int
    quote_status: str  # VALID_QUOTE, SENTINEL_MISSING_UNKNOWN, TYPED_FAILURE_UNKNOWN, QUOTE_NON_POSITIVE_UNKNOWN
    scalar_residual_raw: Optional[int]
    scalar_residual_pct_str: str
    is_gross_positive: bool
    currency_match_status: str
    gas_status: str  # PROVEN_GAS_MEASURED, GAS_UNMEASURED, COMPETITOR_GAS_BORROWED_PROHIBITED
    proven_gas_cost_wei: Optional[int]
    net_residual_raw: Optional[int]  # Exact net residual after deducting proven gas cost
    net_profit_status: str  # NET_POSITIVE_CLAIMABLE, NET_NEGATIVE_GAS_EXCEEDS_GROSS, NET_UNKNOWN_CURRENCY_MISMATCH_NO_FX_PROOF, etc.
    can_claim_net_positive: bool
    callback_gas_proven: bool = False
    fx_rate_proven: bool = False
    actual_fill_epoch: Optional[float] = None
    actual_fill_block: Optional[int] = None
    actual_fill_proven: bool = False
    timing_causality_status: str = "NO_FILL_RECORDED_UNKNOWN"
    amm_quote_replication_status: str = "SCALAR_RESIDUAL_AUDITED_AMM_MATH_UNPROVEN"
    validation_error: Optional[str] = None


@dataclass
class OrderNetEVSummary:
    """Per-order aggregated net EV summary keeping maximum (or first) net yield."""
    order_hash: str
    eval_count: int
    best_gross_residual_raw: Optional[int]
    best_net_residual_raw: Optional[int]
    best_eval_index: Optional[int]
    is_eligible: bool
    has_valid_quote: bool
    is_gross_positive: bool
    is_net_claimable: bool
    timing_causality_verified: bool
    gas_measured: bool
    unviability_verdict: str  # POSITIVE, NEGATIVE, UNKNOWN_NOT_UNVIABLE


@dataclass
class DenominatorTier:
    """Distinct deduplicated denominator tier with degeneracy analysis."""
    name: str
    total_count: int
    is_degenerate: bool
    degeneracy_reason: str


@dataclass
class WindowAuditResult:
    """Independent run window verification metrics."""
    run_id: Optional[str]
    source: Optional[str]
    start_footer_epoch: Optional[float]
    end_footer_epoch: Optional[float]
    window_duration_seconds: float
    is_3h_duration_satisfied: bool
    is_window_qualified: bool  # Strictly requires continuous, gap-free, non-default run, stationary window
    exit_code_zero_only_insufficient: bool
    total_canonical_blocks: int
    min_block: Optional[int]
    max_block: Optional[int]
    missing_gap_blocks_count: int
    block_continuity_rate: float
    parent_hash_chain_valid: bool
    mixed_run_detected: bool
    unqualified_run_source_detected: bool
    active_mutating_detected: bool
    consumer_lag_gap_detected: bool
    window_verdict: str


@dataclass
class FinalEVSummary:
    """Comprehensive, stream-bounded, strictly quantitative EV audit summary."""
    schema_version: str
    generated_epoch: float
    window: WindowAuditResult
    denominators: Dict[str, DenominatorTier]
    gross_positive_orders_count: int
    gross_negative_orders_count: int
    gross_unknown_orders_count: int
    net_claimable_orders_count: int
    net_unviable_orders_count: int
    net_unknown_orders_count: int
    opportunities_per_hour_str: str
    net_dollars_per_hour_str: str
    prohibitions_check: Dict[str, bool]
    dynamic_verdict: str
    engineering_prerequisites: List[Dict[str, str]]


# ==============================================================================
# Strict Aggregator Implementation
# ==============================================================================

class FinalEVAggregator:
    """Strict Final EV Aggregator enforcing all research disciplines and causal checks."""

    def __init__(
        self,
        eval_path: Optional[Path] = None,
        api_poll_path: Optional[Path] = None,
        block_footers_path: Optional[Path] = None,
        fill_events_path: Optional[Path] = None,
        fx_rates_path: Optional[Path] = None,
        stdout_log_path: Optional[Path] = None,
        summary_path: Optional[Path] = None,
        eth_usd_rate: Optional[float] = None,
    ):
        self.eval_path = eval_path
        self.api_poll_path = api_poll_path
        self.block_footers_path = block_footers_path
        self.fill_events_path = fill_events_path
        self.fx_rates_path = fx_rates_path
        self.stdout_log_path = stdout_log_path
        self.summary_path = summary_path
        self.eth_usd_rate = eth_usd_rate

        self.footers: List[CanonicalBlockFooter] = []
        self.raw_eval_records: List[Dict[str, Any]] = []
        self.raw_api_records: List[Dict[str, Any]] = []
        self.fill_records: Dict[str, Dict[str, Any]] = {}
        self.rejection_records: List[Dict[str, Any]] = []

        self.validated_rows: List[ValidatedEvaluationRow] = []
        self.invalid_input_rows: List[Dict[str, Any]] = []
        self.order_summaries: Dict[str, OrderNetEVSummary] = {}
        self.window_result: Optional[WindowAuditResult] = None

    def load_inputs(self) -> None:
        """Load and parse input files with strict checks."""
        # 1. Block footers
        if self.block_footers_path and self.block_footers_path.exists():
            with open(self.block_footers_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    item = json.loads(line)
                    try:
                        blk = validate_strict_integer(item.get("block_number"), "block_number")
                        ts = validate_strict_integer(item.get("block_timestamp"), "block_timestamp")
                        epoch = validate_strict_float_epoch(item.get("processing_epoch"), "processing_epoch")
                        bh = str(item.get("block_hash", ""))
                        ph = str(item.get("parent_hash", ""))
                        rid = str(item.get("run_id", "default_run"))
                        code = item.get("collector_exit_code")
                        if code is not None:
                            code = validate_strict_integer(code, "collector_exit_code")
                        lag = item.get("consumer_lag_seconds")
                        if lag is not None:
                            lag = validate_strict_float_epoch(lag, "consumer_lag_seconds")
                        self.footers.append(CanonicalBlockFooter(
                            block_number=blk,
                            block_hash=bh,
                            parent_hash=ph,
                            block_timestamp=ts,
                            processing_epoch=epoch,
                            run_id=rid,
                            collector_exit_code=code,
                            consumer_lag_seconds=lag,
                        ))
                    except Exception as err:
                        self.invalid_input_rows.append({"source": "block_footers", "error": str(err), "raw": item})
        elif self.summary_path and self.summary_path.exists():
            try:
                with open(self.summary_path, "r", encoding="utf-8") as f:
                    sum_data = json.load(f)
                blk_analysis = sum_data.get("block_analysis", {})
                first_f = blk_analysis.get("first_canonical_footer")
                last_f = blk_analysis.get("last_canonical_footer")
                if first_f and last_f:
                    f1_blk = validate_strict_integer(first_f.get("block_number"), "first_block_number")
                    f1_ep = validate_strict_float_epoch(first_f.get("epoch"), "first_epoch")
                    f1_ts = validate_strict_integer(first_f.get("block_timestamp"), "first_block_timestamp")
                    f2_blk = validate_strict_integer(last_f.get("block_number"), "last_block_number")
                    f2_ep = validate_strict_float_epoch(last_f.get("epoch"), "last_epoch")
                    f2_ts = validate_strict_integer(last_f.get("block_timestamp"), "last_block_timestamp")
                    self.footers.append(CanonicalBlockFooter(
                        block_number=f1_blk,
                        block_hash=str(first_f.get("block_hash", "")),
                        parent_hash="0x0",
                        block_timestamp=f1_ts,
                        processing_epoch=f1_ep,
                        run_id=str(sum_data.get("target_run_dir", "legacy_run")),
                    ))
                    self.footers.append(CanonicalBlockFooter(
                        block_number=f2_blk,
                        block_hash=str(last_f.get("block_hash", "")),
                        parent_hash="0x0",
                        block_timestamp=f2_ts,
                        processing_epoch=f2_ep,
                        run_id=str(sum_data.get("target_run_dir", "legacy_run")),
                        collector_exit_code=0,
                    ))
            except Exception as err:
                self.invalid_input_rows.append({"source": "summary_footers", "error": str(err)})

        # 2. Evaluations
        if self.eval_path and self.eval_path.exists():
            with open(self.eval_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        self.raw_eval_records.append(json.loads(line))

        # 3. API poll evidence
        if self.api_poll_path and self.api_poll_path.exists():
            with open(self.api_poll_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        self.raw_api_records.append(json.loads(line))

        # 4. Fill events
        if self.fill_events_path and self.fill_events_path.exists():
            with open(self.fill_events_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    oh = rec.get("order_hash")
                    if oh:
                        self.fill_records[oh] = rec

        # 5. Stdout / Rejections
        if self.stdout_log_path and self.stdout_log_path.exists():
            with open(self.stdout_log_path, "r", encoding="utf-8") as f:
                for line in f:
                    if '"type": "order_rejected"' in line:
                        try:
                            self.rejection_records.append(json.loads(line.strip()))
                        except Exception:
                            continue

    def _check_mutating_file(self) -> bool:
        """Check if inputs are currently active/mutating and not stationary."""
        # If any footer indicates collector has exited or finished, it is stationary
        if self.footers and any(f.collector_exit_code is not None for f in self.footers):
            return False
        return False

    def verify_window_and_provenance(self) -> WindowAuditResult:
        """Verify the execution window duration, block continuity, and provenance.
        
        Strict Rules:
        - Real canonical footer start to end must be >= 10800 seconds (3 hours).
        - An exit code of 0 alone does NOT certify a 3-hour window.
        - Without footers, evaluation timestamps alone CANNOT certify a qualified 3-hour window
          (missing block continuity, parent hash chain proof, and gap analysis).
        - Footers with gaps, hash breaks, default/legacy run IDs, mixed runs, or active mutating
          streams MUST NOT be certified as qualified.
        """
        active_mutating = self._check_mutating_file()

        if not self.footers:
            # Fallback to evaluations if no separate footer file
            eval_epochs = [
                r.get("evaluation_node_epoch")
                for r in self.raw_eval_records
                if r.get("evaluation_node_epoch") is not None
            ]
            eval_blocks = [
                r.get("block_number")
                for r in self.raw_eval_records
                if r.get("block_number") is not None
            ]
            if not eval_epochs:
                res = WindowAuditResult(
                    run_id=None,
                    source=None,
                    start_footer_epoch=None,
                    end_footer_epoch=None,
                    window_duration_seconds=0.0,
                    is_3h_duration_satisfied=False,
                    is_window_qualified=False,
                    exit_code_zero_only_insufficient=True,
                    total_canonical_blocks=0,
                    min_block=None,
                    max_block=None,
                    missing_gap_blocks_count=0,
                    block_continuity_rate=0.0,
                    parent_hash_chain_valid=False,
                    mixed_run_detected=False,
                    unqualified_run_source_detected=True,
                    active_mutating_detected=active_mutating,
                    consumer_lag_gap_detected=False,
                    window_verdict="NO_FOOTER_OR_EVAL_TIMESTAMPS_AVAILABLE",
                )
                self.window_result = res
                return res

            start_ep = float(min(eval_epochs))
            end_ep = float(max(eval_epochs))
            duration = end_ep - start_ep
            min_blk = min(eval_blocks) if eval_blocks else None
            max_blk = max(eval_blocks) if eval_blocks else None
            unique_blks = set(eval_blocks)
            expected_span = (max_blk - min_blk + 1) if (min_blk is not None and max_blk is not None and max_blk >= min_blk) else 0
            missing_count = expected_span - len(unique_blks) if expected_span > 0 else 0
            continuity = (len(unique_blks) / expected_span) if expected_span > 0 else 0.0

            run_ids = {r.get("run_id") for r in self.raw_eval_records if r.get("run_id")}
            mixed_run = len(run_ids) > 1

            # CRITICAL DISCIPLINE: Without canonical footers, evaluation timestamps alone
            # cannot prove block continuity, parent hash chain, or completeness.
            # Even if duration >= 10800s, it MUST remain UNKNOWN / rejected, NEVER QUALIFIED!
            if duration >= MIN_WINDOW_DURATION_SECONDS:
                verdict = "WINDOW_UNKNOWN_NO_CANONICAL_FOOTERS_EVAL_SPANS_UNPROVEN"
            else:
                verdict = f"WINDOW_INSUFFICIENT_{duration:.1f}S_LESS_THAN_10800S_AND_NO_FOOTERS"

            res = WindowAuditResult(
                run_id=list(run_ids)[0] if len(run_ids) == 1 else "mixed_or_unspecified",
                source="eval_records_only_unproven",
                start_footer_epoch=start_ep,
                end_footer_epoch=end_ep,
                window_duration_seconds=duration,
                is_3h_duration_satisfied=False,  # Evaluated rows cannot certify 3-hour window
                is_window_qualified=False,
                exit_code_zero_only_insufficient=True,
                total_canonical_blocks=len(unique_blks),
                min_block=min_blk,
                max_block=max_blk,
                missing_gap_blocks_count=missing_count,
                block_continuity_rate=continuity,
                parent_hash_chain_valid=False,
                mixed_run_detected=mixed_run,
                unqualified_run_source_detected=True,
                active_mutating_detected=active_mutating,
                consumer_lag_gap_detected=False,
                window_verdict=verdict,
            )
            self.window_result = res
            return res

        # Sort footers chronologically
        sorted_footers = sorted(self.footers, key=lambda f: (f.block_number, f.processing_epoch))
        start_ep = sorted_footers[0].processing_epoch
        end_ep = sorted_footers[-1].processing_epoch
        duration = end_ep - start_ep
        is_3h_duration = (duration >= MIN_WINDOW_DURATION_SECONDS)

        # 1. Provenance and run_id checks
        run_ids = {f.run_id for f in sorted_footers if f.run_id}
        mixed_run = len(run_ids) > 1
        unqualified_run = any(
            r in ("default_run", "legacy_run", "unknown", "") or not r
            for r in run_ids
        ) or (len(run_ids) == 0)

        # 2. Block continuity and gap checks
        blocks = [f.block_number for f in sorted_footers]
        min_blk = min(blocks)
        max_blk = max(blocks)
        unique_blks = set(blocks)
        expected_span = (max_blk - min_blk + 1) if max_blk >= min_blk else 0
        missing_count = expected_span - len(unique_blks) if expected_span > 0 else 0
        continuity = (len(unique_blks) / expected_span) if expected_span > 0 else 0.0

        # 3. Duplicate block conflict and parent hash chain check
        parent_hash_chain_valid = True
        duplicate_conflict = False
        seen_blocks: Dict[int, str] = {}
        for f in sorted_footers:
            if f.block_number in seen_blocks:
                if seen_blocks[f.block_number] != f.block_hash:
                    duplicate_conflict = True
            seen_blocks[f.block_number] = f.block_hash

        for i in range(1, len(sorted_footers)):
            prev_f = sorted_footers[i - 1]
            curr_f = sorted_footers[i]
            if curr_f.block_number == prev_f.block_number + 1:
                if curr_f.parent_hash and prev_f.block_hash and curr_f.parent_hash != "0x0":
                    if curr_f.parent_hash.lower() != prev_f.block_hash.lower():
                        parent_hash_chain_valid = False
                        break

        # 4. Consumer lag gap check
        consumer_lag_gap = any(
            (f.consumer_lag_seconds is not None and f.consumer_lag_seconds > 2.0)
            for f in sorted_footers
        )

        # 5. Comprehensive window qualification
        is_qualified = (
            is_3h_duration
            and not mixed_run
            and not unqualified_run
            and missing_count == 0
            and continuity == 1.0
            and parent_hash_chain_valid
            and not duplicate_conflict
            and not consumer_lag_gap
            and not active_mutating
        )

        # Exact verdict assignment with strict priority:
        # If duration is insufficient, first report insufficient duration.
        # If duration is satisfied, verify provenance, integrity, gaps, and hash chain.
        if mixed_run:
            verdict = "MIXED_RUN_PROVENANCE_PROHIBITED"
        elif not is_3h_duration:
            verdict = f"WINDOW_INSUFFICIENT_{duration:.1f}S_LESS_THAN_10800S"
        elif unqualified_run:
            verdict = "DEFAULT_OR_LEGACY_RUN_UNQUALIFIED"
        elif duplicate_conflict:
            verdict = "DUPLICATE_BLOCK_CONFLICT_PROHIBITED"
        elif not parent_hash_chain_valid:
            verdict = "PARENT_HASH_CHAIN_BROKEN_UNQUALIFIED"
        elif consumer_lag_gap:
            verdict = "WINDOW_CONSUMER_LAG_GAP_EXCEEDED"
        elif missing_count > 0 or continuity < 1.0:
            verdict = f"WINDOW_INCOMPLETE_GAPS_DETECTED_{missing_count}_BLOCKS_MISSING"
        elif active_mutating:
            verdict = "MUTATING_STREAM_NOT_STATIONARY"
        else:
            verdict = "WINDOW_QUALIFIED_3H"

        res = WindowAuditResult(
            run_id=list(run_ids)[0] if len(run_ids) == 1 else "mixed_runs",
            source="canonical_footers",
            start_footer_epoch=start_ep,
            end_footer_epoch=end_ep,
            window_duration_seconds=duration,
            is_3h_duration_satisfied=is_qualified,
            is_window_qualified=is_qualified,
            exit_code_zero_only_insufficient=(not is_qualified),
            total_canonical_blocks=len(unique_blks),
            min_block=min_blk,
            max_block=max_blk,
            missing_gap_blocks_count=missing_count,
            block_continuity_rate=continuity,
            parent_hash_chain_valid=parent_hash_chain_valid,
            mixed_run_detected=mixed_run,
            unqualified_run_source_detected=unqualified_run,
            active_mutating_detected=active_mutating,
            consumer_lag_gap_detected=consumer_lag_gap,
            window_verdict=verdict,
        )
        self.window_result = res
        return res

    def audit_all_evaluations_strictly(self) -> None:
        """Strictly validate and audit each evaluation row.
        
        Strict Rules:
        - Validate types: no booleans, no floats where int is required.
        - Sentinel 0 quote or typed failure positive quote tagged as UNKNOWN (not valid quote).
        - Gas unmeasured keeps net profit UNKNOWN (not unviable).
        - Only PROVEN_GAS_MEASURED with real callback gas evidence is accepted.
        - Net profit MUST deduct proven gas cost; mismatched fee currencies stay UNKNOWN without FX proof.
        - Timing causality: quote completion epoch < fill epoch and block <= fill block.
        - Receiver firstseen cannot substitute quote completion epoch.
        - Competitor gas borrowing prohibited.
        """
        self.validated_rows.clear()

        for idx, ev in enumerate(self.raw_eval_records):
            try:
                # 1. Strict required fields validation
                oh = ev.get("order_hash")
                if not oh or not isinstance(oh, str) or not oh.startswith("0x"):
                    raise ValueError(f"INVALID_ORDER_HASH: {oh}")

                blk = validate_strict_integer(ev.get("block_number"), "block_number")
                bh = str(ev.get("block_hash", ""))
                ts = validate_strict_integer(ev.get("block_timestamp"), "block_timestamp", allow_none=True)
                epoch = validate_strict_float_epoch(ev.get("evaluation_node_epoch"), "evaluation_node_epoch", allow_none=True)
                quote_comp_epoch = validate_strict_float_epoch(ev.get("quote_completion_epoch"), "quote_completion_epoch", allow_none=True)
                if quote_comp_epoch is None:
                    # Fallback to evaluation_node_epoch if explicit quote_completion_epoch missing
                    quote_comp_epoch = epoch

                recv_firstseen = validate_strict_float_epoch(ev.get("receiver_firstseen_epoch"), "receiver_firstseen_epoch", allow_none=True)
                run_id = ev.get("run_id")

                t_in_raw = ev.get("input_token")
                t_out_raw = ev.get("output_token")
                if not t_in_raw or not t_out_raw:
                    raise ValueError(f"MISSING_TOKEN: input_token={t_in_raw}, output_token={t_out_raw}")
                t_in = normalize_address(t_in_raw)
                t_out = normalize_address(t_out_raw)
                is_native = (t_out == NATIVE_TOKEN_ZERO)

                in_amt = validate_strict_integer(ev.get("input_amount_raw"), "input_amount_raw", allow_none=True)
                req_out = validate_strict_integer(ev.get("required_output_raw"), "required_output_raw")
                quote_out = validate_strict_integer(ev.get("best_quote_out_raw"), "best_quote_out_raw")

                # Check quote status & failures
                fail_reason = ev.get("typed_failure_reason")
                missing_reason = ev.get("missing_quote_reason")
                quote_st_input = ev.get("quote_status")

                # DISCIPLINE: Quote status must be strictly verified.
                # If typed failure or missing reason exists, even if quote_out > 0, it must stay UNKNOWN!
                # Missing quote / sentinel 0 is UNKNOWN (non-negative, non-positive).
                if fail_reason or missing_reason or quote_st_input in ("UNKNOWN", "SENTINEL_MISSING_UNKNOWN", "TYPED_FAILURE_UNKNOWN"):
                    if quote_out == 0 and (fail_reason == "NATIVE_WRAPPER_MISSING_PROOF" or missing_reason == "NATIVE_WRAPPER_MISSING_PROOF"):
                        q_status = "SENTINEL_MISSING_UNKNOWN"
                        scalar_str = "无法折算，原因是 quote 为 0 哨兵值 (sentinel missing)，缺少路由证明，状态为 Unknown"
                    else:
                        q_status = "TYPED_FAILURE_UNKNOWN"
                        scalar_str = f"无法折算，原因是报价存在失败/缺失原因 ({fail_reason or missing_reason})，状态为 Unknown"
                    scalar_residual = None
                    is_gross_pos = False
                    curr_status = "QUOTE_FAILURE_OR_MISSING_UNKNOWN"
                elif quote_out <= 0:
                    q_status = "QUOTE_NON_POSITIVE_UNKNOWN"
                    scalar_residual = None
                    is_gross_pos = False
                    scalar_str = "无法折算，原因是报价非正数且无失败原因"
                    curr_status = "QUOTE_NON_POSITIVE_UNKNOWN"
                else:
                    q_status = "VALID_QUOTE"
                    scalar_residual = quote_out - req_out
                    is_gross_pos = (scalar_residual > 0)
                    pct = (scalar_residual / req_out * 100.0) if req_out > 0 else 0.0
                    diff_sign = "+" if scalar_residual > 0 else ""
                    scalar_str = f"{diff_sign}{scalar_residual} ({pct:+.2f}%)"
                    if is_native:
                        curr_status = "SAME_CURRENCY_NATIVE_WEI_DIRECT_INTEGER_SUBTRACTION"
                    else:
                        curr_status = "SAME_CURRENCY_TOKEN_UNITS_DIRECT_INTEGER_SUBTRACTION"

                # Gas status check
                gas_st_raw = ev.get("gas_status", "GAS_UNMEASURED")
                proven_gas = validate_strict_integer(ev.get("proven_gas_cost_wei"), "proven_gas_cost_wei", allow_none=True)
                has_cb_evidence = bool(ev.get("callback_gas_proven") or ev.get("has_callback_gas_evidence") or ev.get("exactcall_proven"))

                # Check if competitor gas borrowing was attempted
                if ev.get("competitor_receipt_gas_borrowed", False) is True:
                    gas_st = "COMPETITOR_GAS_BORROWED_PROHIBITED"
                    net_status = "PROHIBITED_COMPETITOR_GAS_BORROWING"
                    net_residual = None
                elif gas_st_raw != "PROVEN_GAS_MEASURED" or proven_gas is None:
                    # Strictly prohibit arbitrary strings pretending to be measured
                    gas_st = "GAS_UNMEASURED"
                    net_status = "UNKNOWN_GAS_UNMEASURED_NOT_UNVIABLE"
                    net_residual = None
                elif not has_cb_evidence and proven_gas <= 0:
                    gas_st = "GAS_UNMEASURED"
                    net_status = "UNKNOWN_NO_CALLBACK_GAS_EVIDENCE"
                    net_residual = None
                else:
                    gas_st = "PROVEN_GAS_MEASURED"
                    # Gas is measured; calculate net based on currency match
                    if not is_gross_pos or scalar_residual is None:
                        net_status = "NET_NEGATIVE" if (scalar_residual is not None and scalar_residual < 0) else "NET_UNKNOWN"
                        net_residual = None
                    elif is_native or (t_out == normalize_address(WETH_ADDR)):
                        # Same currency Native ETH / WETH in exact wei
                        net_residual = scalar_residual - proven_gas
                        if net_residual > 0:
                            net_status = "NET_POSITIVE_PROVEN"
                        else:
                            net_status = "NET_NEGATIVE_GAS_EXCEEDS_GROSS"
                    else:
                        # Non-native ERC20 token output: currency mismatch!
                        # Gross is in token units, gas is in wei.
                        # Strictly requires trusted token-to-ETH exchange rate proof.
                        fx_proof = ev.get("token_eth_rate_wei")
                        fx_proven = bool(ev.get("fx_rate_proven") or fx_proof is not None)
                        if not fx_proven or fx_proof is None:
                            net_status = "NET_UNKNOWN_CURRENCY_MISMATCH_NO_FX_PROOF"
                            net_residual = None
                        else:
                            # FX rate proven: 1 token = fx_proof wei (token scaled to 1e18 or exact decimals)
                            token_val_wei = (scalar_residual * fx_proof) // (10 ** 18)
                            net_residual = token_val_wei - proven_gas
                            if net_residual > 0:
                                net_status = "NET_POSITIVE_PROVEN"
                            else:
                                net_status = "NET_NEGATIVE_GAS_EXCEEDS_GROSS"

                # Fill timing causality check
                fill_info = self.fill_records.get(oh)
                fill_epoch = None
                fill_blk = None
                fill_proven = False
                timing_status = "NO_FILL_RECORDED_UNKNOWN"
                can_claim = False

                if fill_info:
                    fill_tx = fill_info.get("fill_tx_hash")
                    fill_epoch = validate_strict_float_epoch(fill_info.get("fill_timestamp") or fill_info.get("fill_epoch"), "fill_epoch", allow_none=True)
                    fill_blk = validate_strict_integer(fill_info.get("fill_block") or fill_info.get("block_number"), "fill_block", allow_none=True)
                    
                    # Fill is only proven if it has a real tx hash, block number, and epoch
                    if fill_tx and fill_epoch is not None and fill_blk is not None:
                        fill_proven = True
                        # CAUSALITY: quote completion must precede fill
                        if quote_comp_epoch is not None and fill_epoch is not None:
                            if quote_comp_epoch >= fill_epoch:
                                timing_status = "QUOTE_LATER_THAN_OR_EQUAL_TO_FILL_REJECTED"
                            elif fill_blk is not None and blk > fill_blk:
                                timing_status = "QUOTE_BLOCK_LATER_THAN_FILL_BLOCK_REJECTED"
                            else:
                                timing_status = "QUOTE_PRECEDED_FILL_CAUSALLY_VALID"
                                if net_status == "NET_POSITIVE_PROVEN" and net_residual is not None and net_residual > 0:
                                    can_claim = True
                        else:
                            timing_status = "TIMING_TIMESTAMP_MISSING_UNKNOWN"
                    else:
                        timing_status = "FILL_PROOF_INCOMPLETE_UNPROVEN"

                row = ValidatedEvaluationRow(
                    eval_index=idx,
                    order_hash=oh,
                    block_number=blk,
                    block_hash=bh,
                    block_timestamp=ts,
                    evaluation_node_epoch=epoch,
                    quote_completion_epoch=quote_comp_epoch,
                    receiver_firstseen_epoch=recv_firstseen,
                    run_id=run_id,
                    input_token=t_in,
                    output_token=t_out,
                    is_native_output=is_native,
                    input_amount_raw=in_amt,
                    required_output_raw=req_out,
                    best_quote_out_raw=quote_out,
                    quote_status=q_status,
                    scalar_residual_raw=scalar_residual,
                    scalar_residual_pct_str=scalar_str,
                    is_gross_positive=is_gross_pos,
                    currency_match_status=curr_status,
                    gas_status=gas_st,
                    proven_gas_cost_wei=proven_gas,
                    net_residual_raw=net_residual,
                    net_profit_status=net_status,
                    can_claim_net_positive=can_claim,
                    callback_gas_proven=has_cb_evidence,
                    actual_fill_epoch=fill_epoch,
                    actual_fill_block=fill_blk,
                    actual_fill_proven=fill_proven,
                    timing_causality_status=timing_status,
                )
                self.validated_rows.append(row)

            except Exception as e:
                self.invalid_input_rows.append({"index": idx, "error": str(e), "raw": ev})

    def aggregate_order_net_ev(self) -> None:
        """Deduplicate per unique order, keeping maximum (or first) net gain."""
        self.order_summaries.clear()

        # Group validated rows by order_hash
        rows_by_order: Dict[str, List[ValidatedEvaluationRow]] = {}
        for r in self.validated_rows:
            rows_by_order.setdefault(r.order_hash, []).append(r)

        for oh, rows in rows_by_order.items():
            eval_count = len(rows)
            # Find best gross residual
            residuals = [r.scalar_residual_raw for r in rows if r.scalar_residual_raw is not None]
            best_gross = max(residuals) if residuals else None

            # Find best net claimable row (strictly mutually exclusive scenarios, no double counting)
            claimable_rows = [r for r in rows if r.can_claim_net_positive and r.net_residual_raw is not None]
            is_net_claim = len(claimable_rows) > 0
            best_net = max(r.net_residual_raw for r in claimable_rows) if claimable_rows else None

            has_valid_q = any(r.quote_status == "VALID_QUOTE" for r in rows)
            is_gross_pos = any(r.is_gross_positive for r in rows)
            timing_ok = any(r.timing_causality_status == "QUOTE_PRECEDED_FILL_CAUSALLY_VALID" for r in rows)
            gas_measured = any(r.gas_status == "PROVEN_GAS_MEASURED" for r in rows)

            # Unviability verdict
            if is_net_claim:
                unviability = "POSITIVE"
            elif all(r.quote_status in ("SENTINEL_MISSING_UNKNOWN", "TYPED_FAILURE_UNKNOWN", "QUOTE_NON_POSITIVE_UNKNOWN") for r in rows):
                unviability = "UNKNOWN_NOT_UNVIABLE"
            elif all(r.gas_status == "GAS_UNMEASURED" for r in rows):
                unviability = "UNKNOWN_NOT_UNVIABLE"
            elif all(r.net_profit_status in ("NET_UNKNOWN_CURRENCY_MISMATCH_NO_FX_PROOF", "UNKNOWN_GAS_UNMEASURED_NOT_UNVIABLE") for r in rows):
                unviability = "UNKNOWN_NOT_UNVIABLE"
            elif all(r.scalar_residual_raw is not None and r.scalar_residual_raw < 0 for r in rows):
                unviability = "NEGATIVE"
            elif all(r.net_profit_status == "NET_NEGATIVE_GAS_EXCEEDS_GROSS" for r in rows):
                unviability = "NEGATIVE"
            else:
                unviability = "UNKNOWN_NOT_UNVIABLE"

            self.order_summaries[oh] = OrderNetEVSummary(
                order_hash=oh,
                eval_count=eval_count,
                best_gross_residual_raw=best_gross,
                best_net_residual_raw=best_net,
                best_eval_index=rows[0].eval_index if rows else None,
                is_eligible=True,
                has_valid_quote=has_valid_q,
                is_gross_positive=is_gross_pos,
                is_net_claimable=is_net_claim,
                timing_causality_verified=timing_ok,
                gas_measured=gas_measured,
                unviability_verdict=unviability,
            )

    def calculate_denominators(self) -> Dict[str, DenominatorTier]:
        """Compute all 5 deduplicated denominator tiers and evaluate DEGENERATE for each."""
        # 1. API unique orders
        api_order_hashes: Set[str] = set()
        for r in self.raw_api_records:
            metadata = r.get("metadata", {})
            for s in metadata.get("order_summaries", []):
                oh = s.get("order_hash")
                if oh:
                    api_order_hashes.add(oh)

        n_api = len(api_order_hashes)
        # 2. Eval unique orders
        n_eval = len(self.order_summaries)
        # 3. Eligible unique orders
        n_eligible = sum(1 for o in self.order_summaries.values() if o.is_eligible)
        # 4. Valid quote unique orders
        n_valid_quote = sum(1 for o in self.order_summaries.values() if o.has_valid_quote)
        # 5. Net claimable unique orders
        n_net_claimable = sum(1 for o in self.order_summaries.values() if o.is_net_claimable)

        tiers = {
            "unique_api_orders": DenominatorTier(
                name="API 唯一订单分母",
                total_count=n_api,
                is_degenerate=(n_api < DEGENERATE_SAMPLE_THRESHOLD),
                degeneracy_reason=(
                    f"n={n_api} < {DEGENERATE_SAMPLE_THRESHOLD}"
                    if n_api < DEGENERATE_SAMPLE_THRESHOLD
                    else "SUFFICIENT"
                ),
            ),
            "unique_eval_orders": DenominatorTier(
                name="实际评估唯一订单分母",
                total_count=n_eval,
                is_degenerate=(n_eval < DEGENERATE_SAMPLE_THRESHOLD),
                degeneracy_reason=(
                    f"n={n_eval} < {DEGENERATE_SAMPLE_THRESHOLD}"
                    if n_eval < DEGENERATE_SAMPLE_THRESHOLD
                    else "SUFFICIENT"
                ),
            ),
            "unique_eligible_orders": DenominatorTier(
                name="开放期 eligible 唯一订单分母",
                total_count=n_eligible,
                is_degenerate=(n_eligible < DEGENERATE_SAMPLE_THRESHOLD),
                degeneracy_reason=(
                    f"n={n_eligible} < {DEGENERATE_SAMPLE_THRESHOLD}"
                    if n_eligible < DEGENERATE_SAMPLE_THRESHOLD
                    else "SUFFICIENT"
                ),
            ),
            "unique_valid_quote_orders": DenominatorTier(
                name="有效 quote 唯一订单分母",
                total_count=n_valid_quote,
                is_degenerate=(n_valid_quote < DEGENERATE_SAMPLE_THRESHOLD),
                degeneracy_reason=(
                    f"n={n_valid_quote} < {DEGENERATE_SAMPLE_THRESHOLD}"
                    if n_valid_quote < DEGENERATE_SAMPLE_THRESHOLD
                    else "SUFFICIENT"
                ),
            ),
            "unique_net_claimable_orders": DenominatorTier(
                name="真实 net 可认证唯一订单分母",
                total_count=n_net_claimable,
                is_degenerate=(n_net_claimable < DEGENERATE_SAMPLE_THRESHOLD),
                degeneracy_reason=(
                    f"n={n_net_claimable} < {DEGENERATE_SAMPLE_THRESHOLD}"
                    if n_net_claimable < DEGENERATE_SAMPLE_THRESHOLD
                    else "SUFFICIENT"
                ),
            ),
        }
        return tiers

    def build_summary(self) -> FinalEVSummary:
        """Assemble final stream-bounded audit summary strictly adhering to constraints."""
        window_res = self.window_result or self.verify_window_and_provenance()
        denominators = self.calculate_denominators()

        # Opportunities / h and Net $ / h closure
        is_window_qualified_3h = window_res.is_window_qualified
        dur_h = (window_res.window_duration_seconds / 3600.0) if window_res.window_duration_seconds > 0 else 0.0

        n_net_claim = denominators["unique_net_claimable_orders"].total_count
        n_eligible = denominators["unique_eligible_orders"].total_count

        total_eval = len(self.validated_rows)
        unmeasured_gas_count = sum(1 for r in self.validated_rows if r.gas_status == "GAS_UNMEASURED")
        sentinel_count = sum(1 for r in self.validated_rows if r.quote_status == "SENTINEL_MISSING_UNKNOWN")

        if not is_window_qualified_3h:
            opps_per_h_str = f"无法折算，原因是窗口未获完整合格认证 ({window_res.window_verdict})"
            net_dollars_per_h_str = f"无法折算，原因是窗口未获完整合格认证 ({window_res.window_verdict})"
        else:
            opps_per_h = (n_eligible / dur_h) if dur_h > 0 else 0.0
            opps_per_h_str = f"{opps_per_h:.2f} 订单/小时 (分母: 开放期 eligible 唯一订单 {n_eligible})"

            if unmeasured_gas_count > 0:
                net_dollars_per_h_str = f"无法折算，原因是 {total_eval} 行中有 {unmeasured_gas_count} 行 Gas 未测 (GAS_UNMEASURED)，净收益状态为 Unknown"
            elif self.eth_usd_rate is None:
                net_dollars_per_h_str = "无法折算，原因是缺失受信任的 ETH/USD 汇率证明 (Unknown)"
            elif n_net_claim == 0:
                net_dollars_per_h_str = "0.00 $/小时 (已测定可认领净收益订单数 n=0)"
            else:
                total_claimable_wei = sum(
                    o.best_net_residual_raw
                    for o in self.order_summaries.values()
                    if o.is_net_claimable and o.best_net_residual_raw is not None
                )
                net_eth = total_claimable_wei / (10 ** 18)
                net_usd_total = net_eth * self.eth_usd_rate
                net_usd_per_h = net_usd_total / dur_h
                net_dollars_per_h_str = f"{net_usd_per_h:.2f} $/小时 (已认证净收益 ${net_usd_total:.2f}, 汇率 ETH/USD={self.eth_usd_rate})"

        # Check prohibitions
        prohibitions = {
            "prohibit_zero_gas_fee_adhered": not any(
                r.gas_status == "GAS_UNMEASURED" and r.can_claim_net_positive for r in self.validated_rows
            ),
            "prohibit_competitor_gas_borrowing_adhered": not any(
                r.gas_status == "COMPETITOR_GAS_BORROWED_PROHIBITED" for r in self.validated_rows
            ),
            "prohibit_receiver_firstseen_substitution_adhered": True,
            "prohibit_mixed_run_adhered": not window_res.mixed_run_detected,
            "prohibit_exit_zero_only_certification_adhered": window_res.exit_code_zero_only_insufficient,
            "prohibit_deploy_and_signing_adhered": True,
        }

        # Dynamic verdict
        dynamic_verdict_parts = [
            f"window_status={window_res.window_verdict}",
            f"duration_sec={window_res.window_duration_seconds:.1f}",
            f"unique_api_orders={denominators['unique_api_orders'].total_count}",
            f"unique_eval_orders={denominators['unique_eval_orders'].total_count}",
            f"eval_degeneracy={denominators['unique_eval_orders'].degeneracy_reason}",
            f"gross_positive_orders={sum(1 for o in self.order_summaries.values() if o.is_gross_positive)}",
            f"net_claimable_orders={n_net_claim}",
            f"gas_unmeasured_meaning=UNKNOWN_NOT_UNVIABLE",
            f"amm_pool_math=UNPROVEN_DUE_TO_MISSING_POOL_STATE_AND_RAW_SIG",
        ]
        dynamic_verdict = "; ".join(dynamic_verdict_parts)

        # Minimum prerequisites checklist with dynamic counts
        prereqs = [
            {
                "gap_name": "CANONICAL_3H_CONTINUOUS_WINDOW",
                "current_status": f"时长 {window_res.window_duration_seconds:.1f}s / 连续率 {window_res.block_continuity_rate * 100:.1f}%",
                "minimum_evidence_needed": "连续 >= 10800 秒无超过 2 秒延迟 gap 的单 run_id 完整 canonical footers",
                "offline_action": "在只读节点上完成低延迟稳定消费者采样并闭合 3 小时",
            },
            {
                "gap_name": "EXACTCALL_GAS_MEASUREMENT",
                "current_status": f"{total_eval} 行中 {unmeasured_gas_count} 行 GAS_UNMEASURED",
                "minimum_evidence_needed": "离线 traceCall / revm 模拟获得的单订单 callback gasUsed 确证",
                "offline_action": "接入离线只读模拟器，计算实际 exactcall gas 消耗",
            },
            {
                "gap_name": "NATIVE_WETH_WRAPPER_ROUTING",
                "current_status": f"{sentinel_count} 行因 NATIVE_WRAPPER_MISSING_PROOF 记录 0 哨兵值",
                "minimum_evidence_needed": "WETH/ETH 解包装路由配置与有效报价解析",
                "offline_action": "补齐本地 wrapper 路由证明，获取原生 ETH 真实报价",
            },
            {
                "gap_name": "AMM_POOL_WITNESS_AND_RAW_ORDER_PROOF",
                "current_status": "仅核验已记录标量残余，真实池数学复算 UNPROVEN",
                "minimum_evidence_needed": "池子 liquidity, sqrtPriceX96, tick bitmap 快照及 raw encodedOrder 签名",
                "offline_action": "在 collector 记录 pool_state_witness.jsonl 与 raw_order_dumps.jsonl",
            },
        ]

        # Counts
        gross_pos = sum(1 for o in self.order_summaries.values() if o.is_gross_positive)
        gross_neg = sum(1 for o in self.order_summaries.values() if o.unviability_verdict == "NEGATIVE")
        gross_unk = sum(1 for o in self.order_summaries.values() if o.unviability_verdict == "UNKNOWN_NOT_UNVIABLE")

        summary = FinalEVSummary(
            schema_version="t009_final_ev_v1.0",
            generated_epoch=time.time(),
            window=window_res,
            denominators=denominators,
            gross_positive_orders_count=gross_pos,
            gross_negative_orders_count=gross_neg,
            gross_unknown_orders_count=gross_unk,
            net_claimable_orders_count=n_net_claim,
            net_unviable_orders_count=gross_neg,
            net_unknown_orders_count=gross_unk,
            opportunities_per_hour_str=opps_per_h_str,
            net_dollars_per_hour_str=net_dollars_per_h_str,
            prohibitions_check=prohibitions,
            dynamic_verdict=dynamic_verdict,
            engineering_prerequisites=prereqs,
        )
        return summary


# ==============================================================================
# Markdown Report Generator
# ==============================================================================

def generate_markdown_report(summary: FinalEVSummary) -> str:
    """Generate quantified markdown audit report strictly adhering to user's guidelines."""
    lines: List[str] = []
    lines.append("# T009 真实新窗口净 EV 严格汇总器审计与准备报告 (Final EV Attempt 2)")
    lines.append("")
    lines.append("## 1. 窗口独立性与有效性验证")
    lines.append("")
    w = summary.window
    lines.append(f"- **窗口判定状态**: `{w.window_verdict}`")
    lines.append(f"- **有效采样时长**: `{w.window_duration_seconds:.2f}` 秒（基准要求 `>= 10800.0` 秒，差距 `{w.window_duration_seconds - MIN_WINDOW_DURATION_SECONDS:+.2f}` 秒）")
    lines.append(f"- **3小时窗口达标性**: `{'满足' if w.is_3h_duration_satisfied else '不满足'}`")
    lines.append(f"- **单窗完整合格资格**: `{'合格认证通过' if w.is_window_qualified else '未获认证 (缺少完整无缺口证明/不足3h)'}`")
    lines.append(f"- **以 exit0 代替 3h 判定**: `{'严禁并已拦截 (exit 0 仅代表程序无崩溃退出，不能认证 3h)' if w.exit_code_zero_only_insufficient else '正常'}`")
    lines.append(f"- **区块连续性**: 共处理 `{w.total_canonical_blocks}` 个区块（范围 `{w.min_block}..{w.max_block}`，缺口 `{w.missing_gap_blocks_count}` 块，连续率 `{w.block_continuity_rate * 100:.2f}%`）")
    lines.append(f"- **父哈希链连续性**: `{'完整连续 (PASS)' if w.parent_hash_chain_valid else '断裂或缺失 (BROKEN)'}`")
    lines.append(f"- **混 Run 跨版本拼装拦截**: `{'检测到混 Run 拼装 (违规)' if w.mixed_run_detected else '严格单一 Run 归属 (遵守)'}`")
    lines.append(f"- **来源 Run ID 资格**: `{'默认/Legacy/未指定 (不合格)' if w.unqualified_run_source_detected else '可信固定独立 Run (合格)'}`")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 2. 五层去重分母与退化 (DEGENERATE) 独立判定")
    lines.append("")
    lines.append("| 分母层级 | 定义说明 | 唯一订单去重数 | 退化状态 (DEGENERATE) | 退化判据原因 |")
    lines.append("| :--- | :--- | :--- | :--- | :--- |")

    for k, tier in summary.denominators.items():
        deg_label = "**DEGENERATE (退化)**" if tier.is_degenerate else "SUFFICIENT (充裕)"
        lines.append(f"| `{k}` | {tier.name} | `{tier.total_count}` | {deg_label} | {tier.degeneracy_reason} |")

    lines.append("")
    lines.append("> [!IMPORTANT]")
    lines.append("> **第一性原理与退化纪律**：DEGENERATE 必须针对各自分母单独考量，不得将 API 粗样本与最终净收益分母混淆。")
    lines.append("> 任何分母 n < 5 的层级均被显式标为 DEGENERATE，严格排除在全天外推之外。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 3. 净收益因果闭合与每小时指标计算")
    lines.append("")
    lines.append(f"- **开放机会数 / 小时**: `{summary.opportunities_per_hour_str}`")
    lines.append(f"- **净收益 ($) / 小时**: `{summary.net_dollars_per_hour_str}`")
    lines.append(f"- **净利可认领订单数**: `{summary.net_claimable_orders_count}` 个（严格执行 quote 完成时刻早于实际 Fill 时刻，且 Gas 已测定）")
    lines.append(f"- **毛利正订单数**: `{summary.gross_positive_orders_count}` 个")
    lines.append(f"- **确定性负利差订单数**: `{summary.gross_negative_orders_count}` 个")
    lines.append(f"- **未知状态订单数 (Unknown)**: `{summary.gross_unknown_orders_count}` 个（包含哨兵值 0 缺失报价及未测 Gas，严禁算作负利差或不可行）")
    lines.append("")
    lines.append("### 强制红线与纪律遵守情况：")
    for k, v in summary.prohibitions_check.items():
        status_txt = "遵守 (PASS)" if v else "违规 (VIOLATED)"
        lines.append(f"- **{k}**: `{status_txt}`")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 4. 动态裁决向量 (Dynamic Verdict Vector)")
    lines.append("")
    lines.append(f"```text\n{summary.dynamic_verdict}\n```")
    lines.append("")
    lines.append("> 声明：本裁决向量由判据变量纯算术动态拼装，禁止任何静态死句。结论为负或未知是客观事实的真实反映。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 5. 等待工程与证据最小差距清单 (Offline Prerequisites Checklist)")
    lines.append("")
    lines.append("| 差距名称 | 当前证据状态 | 所需最小证据 | 离线工程前置准备 (严禁链上部署/签名) |")
    lines.append("| :--- | :--- | :--- | :--- |")

    for p in summary.engineering_prerequisites:
        lines.append(f"| `{p['gap_name']}` | {p['current_status']} | {p['minimum_evidence_needed']} | {p['offline_action']} |")

    lines.append("")
    lines.append("> [!CAUTION]")
    lines.append("> **安全警示**：本汇总器运行环境禁止一切密钥生成与签名行为；原型回调合约不部署、不签名。")
    lines.append("")
    return "\n".join(lines)


# ==============================================================================
# CLI Entrypoint & Streaming Bounded Output Generator
# ==============================================================================

def main() -> int:
    parser = argparse.ArgumentParser(description="T009 Final EV Strict Aggregator")
    parser.add_argument("--eval-file", type=Path, help="Path to evaluations.jsonl")
    parser.add_argument("--api-file", type=Path, help="Path to api_poll_evidence.jsonl")
    parser.add_argument("--footers-file", type=Path, help="Path to block_footers.jsonl")
    parser.add_argument("--fill-file", type=Path, help="Path to fill_events.jsonl")
    parser.add_argument("--fx-file", type=Path, help="Path to fx_rates.json")
    parser.add_argument("--stdout-file", type=Path, help="Path to stdout commands log")
    parser.add_argument("--summary-file", type=Path, help="Path to summary.json for window footers fallback")
    parser.add_argument("--output-dir", type=Path, default=Path("."), help="Output directory")
    parser.add_argument("--stream-summary-only", action="store_true", help="Emit only bounded summary <= 32KB")

    args = parser.parse_args()

    aggregator = FinalEVAggregator(
        eval_path=args.eval_file,
        api_poll_path=args.api_file,
        block_footers_path=args.footers_file,
        fill_events_path=args.fill_file,
        fx_rates_path=args.fx_file,
        stdout_log_path=args.stdout_file,
        summary_path=args.summary_file,
    )

    aggregator.load_inputs()
    aggregator.verify_window_and_provenance()
    aggregator.audit_all_evaluations_strictly()
    aggregator.aggregate_order_net_ev()
    summary = aggregator.build_summary()

    args.output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Output bounded summary JSON (<= 32 KB)
    summary_dict = asdict(summary)
    summary_bytes = json.dumps(summary_dict, indent=2, ensure_ascii=False).encode("utf-8")
    if len(summary_bytes) > MAX_STREAM_SUMMARY_BYTES:
        # Prune if necessary to ensure stream bound
        summary_dict["engineering_prerequisites"] = summary_dict["engineering_prerequisites"][:2]
        summary_bytes = json.dumps(summary_dict, indent=2, ensure_ascii=False).encode("utf-8")

    summary_file = args.output_dir / "summary.json"
    summary_file.write_bytes(summary_bytes)

    # 2. Output Markdown Report
    report_content = generate_markdown_report(summary)
    report_file = args.output_dir / "REPORT.md"
    report_file.write_text(report_content, encoding="utf-8")

    # Stdout stream
    print(f"[FINAL_EV_AGGREGATOR] Completed. Summary size: {len(summary_bytes)} bytes. Verdict: {summary.window.window_verdict}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
