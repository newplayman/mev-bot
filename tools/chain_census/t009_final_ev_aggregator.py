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
MIN_WINDOW_DURATION_SECONDS = 10800.0  # Strict 3 hours = 10800 seconds
DEGENERATE_SAMPLE_THRESHOLD = 5
MAX_STREAM_SUMMARY_BYTES = 32768  # 32 KB upper bound for bounded summary


def sha256_path(path: Path) -> str:
    """Hash large evidence files incrementally with bounded memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_hash32(value: Any) -> bool:
    return (isinstance(value, str) and len(value) == 66 and value.startswith("0x")
            and all(char in "0123456789abcdefABCDEF" for char in value[2:]))


def is_address20(value: Any) -> bool:
    return (isinstance(value, str) and len(value) == 42 and value.startswith("0x")
            and all(char in "0123456789abcdefABCDEF" for char in value[2:]))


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
        int_val = int(val, 16) if isinstance(val, str) and val.lower().startswith("0x") else int(val)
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
    parent_hash: Optional[str]
    block_timestamp: int
    processing_epoch: float
    received_epoch: Optional[float] = None
    run_id: Optional[str] = None
    collector_exit_code: Optional[int] = None
    consumer_lag_seconds: Optional[float] = None
    source: Optional[str] = None
    complete: bool = False
    status: str = "UNKNOWN"
    source_id: Optional[str] = None
    evaluation_count: Optional[int] = None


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
    fill_observation_epoch: Optional[float] = None
    fill_block_timestamp: Optional[int] = None
    fill_event_time_precision: str = "UNKNOWN"
    simulated_net_residual_wei: Optional[int] = None
    simulated_net_status: str = "SIMULATED_NET_UNKNOWN"
    simulation_evidence_proven: bool = False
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
    best_simulated_net_residual_wei: Optional[int] = None
    simulated_net_status: str = "SIMULATED_NET_UNKNOWN"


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
    footer_completeness_proven: bool = False
    source_run_bound: bool = False
    evaluation_binding_proven: bool = False
    owner_terminal_bound: bool = False
    files_stable: bool = False
    required_streams_present: bool = False
    invalid_input_count: int = 0
    head_footer_binding_proven: bool = False
    parent_hash_chain_status: str = "UNAVAILABLE"
    owner_terminal_status: str = "UNKNOWN"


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
    simulated_net_positive_orders_count: int
    simulated_net_negative_orders_count: int
    simulated_net_unknown_orders_count: int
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
        owner_status_path: Optional[Path] = None,
        source_manifest_path: Optional[Path] = None,
        execution_record_path: Optional[Path] = None,
        collector_source_path: Optional[Path] = None,
        run_root: Optional[Path] = None,
        sampling_gaps_path: Optional[Path] = None,
        simulation_path: Optional[Path] = None,
        runtime_interface_path: Optional[Path] = None,
        owner_source_path: Optional[Path] = None,
    ):
        self.eval_path = eval_path
        self.api_poll_path = api_poll_path
        self.block_footers_path = block_footers_path
        self.fill_events_path = fill_events_path
        self.fx_rates_path = fx_rates_path
        self.stdout_log_path = stdout_log_path
        self.summary_path = summary_path
        self.owner_status_path = owner_status_path
        self.source_manifest_path = source_manifest_path
        self.execution_record_path = execution_record_path
        self.collector_source_path = collector_source_path
        self.run_root = run_root
        self.sampling_gaps_path = sampling_gaps_path
        self.simulation_path = simulation_path
        self.runtime_interface_path = runtime_interface_path
        self.owner_source_path = owner_source_path
        self.eth_usd_rate = eth_usd_rate

        self.footers: List[CanonicalBlockFooter] = []
        self.raw_eval_records: List[Dict[str, Any]] = []
        self.raw_api_records: List[Dict[str, Any]] = []
        self.fill_records: Dict[str, Dict[str, Any]] = {}
        self.duplicate_fill_order_hashes: Set[str] = set()
        self.rejection_records: List[Dict[str, Any]] = []

        self.validated_rows: List[ValidatedEvaluationRow] = []
        self.invalid_input_rows: List[Dict[str, Any]] = []
        self.order_summaries: Dict[str, OrderNetEVSummary] = {}
        self.window_result: Optional[WindowAuditResult] = None
        self._input_stat: Dict[str, Tuple[int, int]] = {}
        self._input_sha256: Dict[str, str] = {}
        self.owner_terminal_evidence: Optional[Dict[str, Any]] = None
        self.fx_records: List[Dict[str, Any]] = []
        self.summary_diagnostic_epochs: List[float] = []
        self._load_mutated = False
        self.head_records: Dict[int, Dict[str, Any]] = {}
        self.simulation_records: Dict[Tuple[str, int], Dict[str, Any]] = {}
        self.source_manifest: Optional[Dict[str, Any]] = None
        self.execution_record: Optional[Dict[str, Any]] = None
        self.runtime_interface: Optional[Dict[str, Any]] = None
        self.derived_run_id: Optional[str] = None
        self.derived_source_id: Optional[str] = None
        self.owner_terminal_status = "UNKNOWN"

    def load_inputs(self) -> None:
        """Load and parse input files with strict checks."""
        input_paths = (self.block_footers_path, self.eval_path, self.api_poll_path,
                       self.fill_events_path, self.fx_rates_path, self.stdout_log_path,
                       self.summary_path, self.owner_status_path, self.source_manifest_path,
                       self.execution_record_path, self.collector_source_path, self.sampling_gaps_path,
                       self.simulation_path, self.runtime_interface_path, self.owner_source_path)
        start_stats = {}
        for path in input_paths:
            if path and path.exists():
                st = path.stat()
                start_stats[str(path)] = (st.st_size, st.st_mtime_ns)
        # 1. Block footers
        if self.block_footers_path and self.block_footers_path.exists():
            with open(self.block_footers_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        item = json.loads(line)
                        if not isinstance(item, dict):
                            raise ValueError("RUNTIME_RECORD_NOT_OBJECT")
                        if item.get("type") == "head":
                            head_number = validate_strict_integer(item.get("number"), "head_number")
                            head_hash = item.get("hash")
                            if not is_hash32(head_hash) or head_number in self.head_records:
                                raise ValueError("HEAD_IDENTITY_INVALID_OR_DUPLICATE")
                            self.head_records[head_number] = item
                            continue
                        if item.get("type") in ("order_rejected", "order_verified", "order_resolved"):
                            continue
                        if item.get("type") != "block_footer":
                            raise ValueError("FOOTER_TYPE_MISSING")
                        blk = validate_strict_integer(item.get("block_number"), "block_number")
                        ts = validate_strict_integer(item.get("block_timestamp"), "block_timestamp")
                        epoch = validate_strict_float_epoch(item.get("epoch"), "epoch")
                        bh = str(item.get("block_hash", ""))
                        ph = str(item.get("parent_hash", ""))
                        rid = item.get("run_id")
                        if rid is not None and (not isinstance(rid, str) or not rid):
                            raise ValueError("FOOTER_RUN_ID_INVALID")
                        code = item.get("collector_exit_code")
                        if code is not None:
                            code = validate_strict_integer(code, "collector_exit_code")
                        lag = item.get("consumer_lag_seconds", item.get("consumer_lag_s"))
                        if lag is not None:
                            lag = validate_strict_float_epoch(lag, "consumer_lag_seconds")
                        self.footers.append(CanonicalBlockFooter(
                            block_number=blk,
                            block_hash=bh,
                            parent_hash=ph if ph else None,
                            block_timestamp=ts,
                            processing_epoch=epoch,
                            received_epoch=validate_strict_float_epoch(item.get("received_epoch"), "received_epoch", allow_none=True),
                            run_id=rid,
                            collector_exit_code=code,
                            consumer_lag_seconds=lag,
                            complete=item.get("complete") is True,
                            status=str(item.get("status", "UNKNOWN")),
                            source_id=item.get("source_id") if isinstance(item.get("source_id"), str) else None,
                            source=item.get("source") if isinstance(item.get("source"), str) else None,
                            evaluation_count=validate_strict_integer(item.get("evaluation_count"), "evaluation_count", allow_none=True),
                        ))
                    except Exception as err:
                        self.invalid_input_rows.append({"source": "block_footers", "error": str(err), "raw": item})
        if self.summary_path and self.summary_path.exists():
            try:
                with open(self.summary_path, "r", encoding="utf-8") as f:
                    sum_data = json.load(f)
                terminal = sum_data.get("owner_terminal")
                self.owner_terminal_evidence = terminal if isinstance(terminal, dict) else None
                block_analysis = sum_data.get("block_analysis", {})
                if isinstance(block_analysis, dict):
                    for key in ("first_canonical_footer", "last_canonical_footer"):
                        footer = block_analysis.get(key)
                        if isinstance(footer, dict):
                            value = validate_strict_float_epoch(footer.get("epoch"), "summary_diagnostic_epoch", allow_none=True)
                            if value is not None:
                                self.summary_diagnostic_epochs.append(value)
            except Exception as err:
                self.invalid_input_rows.append({"source": "summary_footers", "error": str(err)})
        if self.owner_status_path and self.owner_status_path.exists():
            try:
                status_data = json.loads(self.owner_status_path.read_text(encoding="utf-8"))
                self.owner_terminal_evidence = status_data if isinstance(status_data, dict) else None
            except Exception as err:
                self.invalid_input_rows.append({"source": "owner_status", "error": str(err)})

        if self.source_manifest_path and self.source_manifest_path.exists():
            try:
                self.source_manifest = json.loads(self.source_manifest_path.read_text(encoding="utf-8"))
            except Exception as err:
                self.invalid_input_rows.append({"source": "source_manifest", "error": str(err)})
        if self.execution_record_path and self.execution_record_path.exists():
            try:
                self.execution_record = json.loads(self.execution_record_path.read_text(encoding="utf-8"))
            except Exception as err:
                self.invalid_input_rows.append({"source": "execution_record", "error": str(err)})
        if self.runtime_interface_path and self.runtime_interface_path.exists():
            try:
                self.runtime_interface = json.loads(self.runtime_interface_path.read_text(encoding="utf-8"))
            except Exception as err:
                self.invalid_input_rows.append({"source": "runtime_interface", "error": str(err)})

        # 2. Evaluations
        if self.eval_path and self.eval_path.exists():
            with open(self.eval_path, "r", encoding="utf-8") as f:
                for line_no, line in enumerate(f, 1):
                    if line.strip():
                        try:
                            record = json.loads(line)
                            if isinstance(record, dict):
                                self.raw_eval_records.append(record)
                            else:
                                self.invalid_input_rows.append({"source": "evaluations", "line": line_no, "error": "ROW_NOT_OBJECT"})
                        except Exception as err:
                            self.invalid_input_rows.append({"source": "evaluations", "line": line_no, "error": str(err)})

        # 3. API poll evidence
        if self.api_poll_path and self.api_poll_path.exists():
            with open(self.api_poll_path, "r", encoding="utf-8") as f:
                for line_no, line in enumerate(f, 1):
                    if line.strip():
                        try:
                            record = json.loads(line)
                            if isinstance(record, dict):
                                self.raw_api_records.append(record)
                            else:
                                self.invalid_input_rows.append({"source": "api_poll", "line": line_no, "error": "ROW_NOT_OBJECT"})
                        except Exception as err:
                            self.invalid_input_rows.append({"source": "api_poll", "line": line_no, "error": str(err)})

        # 4. Fill events
        if self.fill_events_path and self.fill_events_path.exists():
            with open(self.fill_events_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception as err:
                        self.invalid_input_rows.append({"source": "fill_events", "error": str(err)})
                        continue
                    if not isinstance(rec, dict):
                        self.invalid_input_rows.append({"source": "fill_events", "error": "ROW_NOT_OBJECT"})
                        continue
                    oh = rec.get("order_hash")
                    if oh:
                        if oh in self.fill_records or oh in self.duplicate_fill_order_hashes:
                            if oh not in self.duplicate_fill_order_hashes:
                                self.invalid_input_rows.append({"source": "fill_events", "error": "DUPLICATE_ORDER_FILL_EVIDENCE", "order_hash": oh})
                            self.duplicate_fill_order_hashes.add(oh)
                            self.fill_records.pop(oh, None)
                        else:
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

        if self.fx_rates_path and self.fx_rates_path.exists():
            raw_fx = self.fx_rates_path.read_text(encoding="utf-8")
            try:
                decoded = json.loads(raw_fx)
                if isinstance(decoded, list):
                    self.fx_records = [x for x in decoded if isinstance(x, dict)]
                elif isinstance(decoded, dict):
                    rows = decoded.get("rates")
                    self.fx_records = [x for x in rows if isinstance(x, dict)] if isinstance(rows, list) else [decoded]
            except json.JSONDecodeError:
                for line_no, line in enumerate(raw_fx.splitlines(), 1):
                    if line.strip():
                        try:
                            item = json.loads(line)
                            if isinstance(item, dict):
                                self.fx_records.append(item)
                            else:
                                self.invalid_input_rows.append({"source": "fx_rates", "line": line_no, "error": "ROW_NOT_OBJECT"})
                        except Exception as err:
                            self.invalid_input_rows.append({"source": "fx_rates", "line": line_no, "error": str(err)})
        if self.simulation_path and self.simulation_path.exists():
            with self.simulation_path.open("r", encoding="utf-8") as f:
                for line_no, line in enumerate(f, 1):
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                        if not isinstance(record, dict):
                            raise ValueError("ROW_NOT_OBJECT")
                        key = (str(record.get("order_hash", "")).lower(),
                               validate_strict_integer(record.get("block_number"), "simulation_block"))
                        if not key[0] or key in self.simulation_records:
                            raise ValueError("SIMULATION_IDENTITY_MISSING_OR_DUPLICATE")
                        self.simulation_records[key] = record
                    except Exception as err:
                        self.invalid_input_rows.append({"source": "callback_simulation", "line": line_no, "error": str(err)})

        for path in (self.block_footers_path, self.eval_path, self.api_poll_path,
                     self.fill_events_path, self.fx_rates_path, self.stdout_log_path,
                     self.summary_path, self.owner_status_path, self.source_manifest_path,
                     self.execution_record_path, self.collector_source_path, self.sampling_gaps_path,
                     self.simulation_path, self.runtime_interface_path, self.owner_source_path):
            if path and path.exists():
                st = path.stat()
                self._input_stat[str(path)] = (st.st_size, st.st_mtime_ns)
                self._input_sha256[str(path)] = sha256_path(path)
                after = path.stat()
                if (after.st_size, after.st_mtime_ns) != start_stats.get(str(path)):
                    self._load_mutated = True
        self._establish_derived_run_binding()

    def _establish_derived_run_binding(self) -> None:
        """Bind the deployed collector's real schema without changing its JSONL records."""
        owner = self.owner_terminal_evidence or {}
        manifest = self.source_manifest or {}
        execution = self.execution_record or {}
        if "collector_source_sha256" in manifest:
            self._establish_packetresume_binding()
            return
        if not (self.source_manifest_path and self.execution_record_path and
                self.collector_source_path and self.run_root and
                self.run_root.is_dir()):
            if self.source_manifest_path and self.collector_source_path and self.owner_source_path \
                    and self.runtime_interface_path and self.run_root and self.run_root.is_dir():
                self._establish_packetresume_binding()
            return
        try:
            collector_sha = manifest.get("collector_sha256")
            if not is_hash32("0x" + str(collector_sha)) or not isinstance(collector_sha, str):
                return
            if sha256_path(self.collector_source_path) != collector_sha:
                return
            if execution.get("collector_sha256") != collector_sha:
                return
            if execution.get("source_manifest_sha256") != sha256_path(self.source_manifest_path):
                return
            owner_argv = owner.get("collector_argv")
            if not isinstance(owner_argv, list) or "--out-dir" not in owner_argv:
                return
            argv_out = owner_argv[owner_argv.index("--out-dir") + 1]
            remote_root = execution.get("run_root")
            if not isinstance(remote_root, str) or argv_out != str(Path(remote_root) / "collector"):
                return
            if execution.get("collector_commit") not in (None, manifest.get("collector_commit")):
                return
            source_commit = manifest.get("collector_commit", manifest.get("source_commit"))
            if not isinstance(source_commit, str) or not source_commit:
                return
            if execution.get("accepted_commit", source_commit) != source_commit:
                return
            if manifest.get("bundle_version") not in (None, 6):
                return
            stage_root = execution.get("stage_root")
            try:
                script_position = next(i for i, value in enumerate(owner_argv)
                                       if isinstance(value, str) and value.endswith("/t009_shadowfiller.py"))
                if not isinstance(stage_root, str) or owner_argv[script_position] != str(
                        Path(stage_root) / "package/tools/chain_census/t009_shadowfiller.py"):
                    return
            except StopIteration:
                return
            execution_status = execution.get("status", "")
            if not isinstance(execution_status, str) or execution_status.startswith("NOT_RUN"):
                return
            expected_files = {
                "runtime_evidence.jsonl": self.block_footers_path,
                "evaluations.jsonl": self.eval_path,
                "api_poll_evidence.jsonl": self.api_poll_path,
            }
            if self.sampling_gaps_path:
                expected_files["sampling_gaps.jsonl"] = self.sampling_gaps_path
            for basename, path in expected_files.items():
                if path is None or not path.exists() or path.name != basename:
                    return
                if path.resolve().parent != self.run_root.resolve():
                    return
            evidence_hashes = execution.get("evidence")
            if not isinstance(evidence_hashes, dict):
                return
            bound_paths = dict(expected_files)
            bound_paths["owner_state.json"] = self.owner_status_path
            for basename, path in bound_paths.items():
                expected = evidence_hashes.get(basename)
                if (path is None or not isinstance(expected, dict)
                        or expected.get("sha256") != sha256_path(path)
                        or expected.get("bytes") != path.stat().st_size):
                    return
            owner_started = validate_strict_float_epoch(owner.get("collector_started_epoch"), "collector_started_epoch", allow_none=True)
            owner_pid = validate_strict_integer(owner.get("collector_pid"), "collector_pid", allow_none=True)
            if owner_started is None or owner_pid is None or owner_pid <= 0:
                return
            run_material = f"{remote_root}\n{owner_pid}\n{owner_started:.9f}\n{collector_sha}"
            self.derived_run_id = "derived:" + hashlib.sha256(run_material.encode()).hexdigest()
            self.derived_source_id = collector_sha
            self.owner_terminal_status = str(owner.get("status", "UNKNOWN"))
        except (OSError, ValueError, TypeError, IndexError):
            return

    def _establish_packetresume_binding(self) -> None:
        """Bind packetresume contract (collector 094c / owner 5daa) to actual owner argv."""
        manifest = self.source_manifest or {}
        interface = self.runtime_interface or {}
        owner = self.owner_terminal_evidence or {}
        try:
            collector_sha = manifest.get("collector_source_sha256")
            owner_sha = manifest.get("owner_source_sha256")
            files = manifest.get("files")
            if not isinstance(files, dict):
                return
            if not isinstance(collector_sha, str) or sha256_path(self.collector_source_path) != collector_sha:
                return
            if not isinstance(owner_sha, str) or sha256_path(self.owner_source_path) != owner_sha:
                return
            if files.get("tools/chain_census/t009_shadowfiller.py") != collector_sha:
                return
            if files.get("tools/chain_census/t009_nodeactivate_owner.py") != owner_sha:
                return
            if files.get("runtime_interface.json") != sha256_path(self.runtime_interface_path):
                return
            if (interface.get("task") != "T009_NODEACTIVATE_LUNA"
                    or interface.get("mode") != "READ_ONLY_UNISWAPX_SHADOWFILL"
                    or interface.get("collector_valid_target_seconds") != 11100
                    or interface.get("run_root") != "/data/census_work/<unique-run-id>/run"):
                return
            execution = self.execution_record or {}
            if not (self.execution_record_path and self.execution_record_path.exists()):
                return
            if (execution.get("collector_source_sha256") != collector_sha
                    or execution.get("owner_source_sha256") != owner_sha
                    or execution.get("source_manifest_sha256") != sha256_path(self.source_manifest_path)
                    or execution.get("runtime_interface_sha256") != sha256_path(self.runtime_interface_path)
                    or execution.get("accepted_commit") != manifest.get("commit")):
                return
            collector_argv = owner.get("collector_argv")
            gate_argv = owner.get("gate_argv")
            if not isinstance(collector_argv, list) or not isinstance(gate_argv, list):
                return
            out_index = collector_argv.index("--out-dir")
            duration_index = collector_argv.index("--duration")
            work_index = gate_argv.index("--work-dir")
            out_root = Path(collector_argv[out_index + 1])
            collector_duration = validate_strict_integer(collector_argv[duration_index + 1], "collector_duration")
            remote_run = Path(gate_argv[work_index + 1])
            remote_stage = remote_run.parent
            script_index = next(i for i, v in enumerate(collector_argv)
                                if isinstance(v, str) and v.endswith("/t009_shadowfiller.py"))
            script_path = Path(collector_argv[script_index])
            if (out_root.parent != remote_run or out_root.name != "collector"
                    or collector_duration != interface.get("collector_valid_target_seconds")
                    or owner.get("collector_target_valid_seconds") != collector_duration
                    or script_path != remote_stage / "package/tools/chain_census/t009_shadowfiller.py"):
                return
            if str(remote_stage).count("/") < 3 or not str(remote_stage).startswith("/data/census_work/"):
                return
            run_placeholder = interface.get("run_root", "").replace(
                "<unique-run-id>", remote_stage.name)
            stage_placeholder = interface.get("stage_root", "").replace(
                "<unique-run-id>", remote_stage.name)
            if str(remote_run) != run_placeholder or str(remote_stage) != stage_placeholder:
                return
            if (execution.get("run_root") != str(remote_run)
                    or execution.get("stage_root") != str(remote_stage)
                    or execution.get("local_run_root") != str(self.run_root.resolve())):
                return
            local_expected = {
                "runtime_evidence.jsonl": self.block_footers_path,
                "evaluations.jsonl": self.eval_path,
                "api_poll_evidence.jsonl": self.api_poll_path,
                "sampling_gaps.jsonl": self.sampling_gaps_path,
            }
            for basename, path in local_expected.items():
                if path is None or not path.exists() or path.name != basename \
                        or path.resolve().parent != self.run_root.resolve():
                    return
            if self.sampling_gaps_path.stat().st_size != 0:
                return
            frozen_evidence = execution.get("evidence")
            if not isinstance(frozen_evidence, dict):
                return
            expected_paths = dict(local_expected)
            expected_paths["owner_state.json"] = self.owner_status_path
            if set(frozen_evidence) != set(expected_paths):
                return
            for basename, path in expected_paths.items():
                frozen = frozen_evidence.get(basename)
                if (path is None or not isinstance(frozen, dict)
                        or frozen.get("sha256") != sha256_path(path)
                        or frozen.get("bytes") != path.stat().st_size):
                    return
            owner_started = validate_strict_float_epoch(owner.get("collector_started_epoch"), "collector_started_epoch", allow_none=True)
            owner_pid = validate_strict_integer(owner.get("collector_pid"), "collector_pid", allow_none=True)
            if owner_started is None or owner_pid is None or owner_pid <= 0:
                return
            commit = manifest.get("commit")
            if not isinstance(commit, str) or not commit:
                return
            material = f"{remote_run}\n{owner_pid}\n{owner_started:.9f}\n{collector_sha}\n{commit}\n{sha256_path(self.execution_record_path)}"
            self.derived_run_id = "derived:" + hashlib.sha256(material.encode()).hexdigest()
            self.derived_source_id = collector_sha
            self.owner_terminal_status = str(owner.get("status", "UNKNOWN"))
        except (OSError, ValueError, TypeError, IndexError, StopIteration):
            return

    def _check_mutating_file(self) -> bool:
        """Check if inputs are currently active/mutating and not stationary."""
        if self._load_mutated:
            return True
        for path, loaded_stat in self._input_stat.items():
            try:
                p = Path(path)
                st = p.stat()
                if (st.st_size, st.st_mtime_ns) != loaded_stat:
                    return True
                if sha256_path(p) != self._input_sha256.get(path):
                    return True
            except OSError:
                return True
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
            if self.summary_diagnostic_epochs:
                eval_epochs = list(self.summary_diagnostic_epochs)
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

        # Deployed T009 v6 has no run/source IDs in JSONL. Bind them from its
        # real owner state + execution record + hashed source manifest instead.
        actual_v6_binding = self.derived_run_id is not None and self.derived_source_id is not None
        run_ids = {f.run_id for f in sorted_footers if f.run_id}
        source_ids = {f.source_id for f in sorted_footers if f.source_id}
        if actual_v6_binding:
            run_ids.add(self.derived_run_id)
            source_ids.add(self.derived_source_id)
        mixed_run = len(run_ids) != 1 or len(source_ids) != 1
        unqualified_run = any(
            not isinstance(r, str) or not r or r.lower() in ("default_run", "legacy_run", "unknown")
            for r in run_ids
        ) or len(source_ids) != 1 or None in source_ids or "" in source_ids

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
                duplicate_conflict = True
            seen_blocks[f.block_number] = f.block_hash

        parent_hashes_available = all(is_hash32(f.parent_hash) for f in sorted_footers)
        for i in range(1, len(sorted_footers)):
            prev_f = sorted_footers[i - 1]
            curr_f = sorted_footers[i]
            if curr_f.processing_epoch <= prev_f.processing_epoch:
                parent_hash_chain_valid = False
                break
            if parent_hashes_available and curr_f.parent_hash.lower() != prev_f.block_hash.lower():
                parent_hash_chain_valid = False
                break
        hash_shape_valid = all(is_hash32(f.block_hash) for f in sorted_footers)
        if parent_hashes_available:
            hash_shape_valid = hash_shape_valid and all(is_hash32(f.parent_hash) for f in sorted_footers)
        parent_hash_chain_valid = parent_hash_chain_valid and hash_shape_valid and parent_hashes_available
        parent_hash_chain_status = "VERIFIED" if parent_hash_chain_valid else (
            "UNAVAILABLE_PARENT_HASH_ABSENT" if not parent_hashes_available else "BROKEN"
        )
        header_footer_binding = (bool(actual_v6_binding)
            and set(self.head_records) == {f.block_number for f in sorted_footers}
            and all(
            (h := self.head_records.get(f.block_number)) is not None
            and h.get("hash") == f.block_hash
            and h.get("timestamp") == f.block_timestamp
            for f in sorted_footers
        ))
        footer_complete = all(f.complete and f.status == "COMPLETE" for f in sorted_footers)

        # 4. Consumer lag gap check
        consumer_lag_gap = any(
            f.consumer_lag_seconds is None or f.consumer_lag_seconds < 0 or f.consumer_lag_seconds > 2.0
            for f in sorted_footers
        )
        eval_run_ids = {r.get("run_id") for r in self.raw_eval_records if r.get("run_id")}
        eval_source_ids = {r.get("source_id") for r in self.raw_eval_records if r.get("source_id")}
        footer_by_block = {f.block_number: f for f in sorted_footers}
        eval_binding_matches = all(
            (not r.get("run_id") or r.get("run_id") in run_ids)
            and (not r.get("source_id") or r.get("source_id") in source_ids)
            and r.get("block_hash") == f.block_hash
            for r in self.raw_eval_records
            for f in [footer_by_block.get(r.get("block_number"))]
            if f is not None
        ) and all(r.get("block_number") in footer_by_block for r in self.raw_eval_records)
        eval_count_matches = all(
            f.evaluation_count is not None and
            sum(1 for r in self.raw_eval_records if r.get("block_number") == f.block_number) == f.evaluation_count
            for f in sorted_footers
        )
        raw_provenance_ok = (eval_run_ids.issubset(run_ids) and eval_source_ids.issubset(source_ids))
        eval_matches = (not self.invalid_input_rows and raw_provenance_ok and eval_binding_matches and
                        eval_count_matches and (bool(self.raw_eval_records) or actual_v6_binding))
        terminal = self.owner_terminal_evidence or {}
        terminal_path = terminal.get("evidence_path")
        terminal_hash = self._input_sha256.get(str(terminal_path)) if terminal_path else None
        terminal_pid = terminal.get("pid")
        terminal_code = terminal.get("exit_code")
        synthetic_terminal_ok = (
            terminal.get("status") == "EXITED"
            and isinstance(terminal_pid, int) and not isinstance(terminal_pid, bool) and terminal_pid > 0
            and isinstance(terminal_code, int) and not isinstance(terminal_code, bool) and terminal_code == 0
            and len(run_ids) == 1 and terminal.get("run_id") == next(iter(run_ids))
            and len(source_ids) == 1 and terminal.get("source_id") == next(iter(source_ids))
            and self.summary_path is not None
            and str(terminal_path) == str(self.summary_path)
            and terminal_hash is not None and terminal.get("evidence_sha256") == terminal_hash
        )
        try:
            owner_finished = validate_strict_float_epoch(terminal.get("owner_finished_epoch"), "owner_finished_epoch", allow_none=True)
            collector_started = validate_strict_float_epoch(terminal.get("collector_started_epoch"), "collector_started_epoch", allow_none=True)
            collector_exit = validate_strict_integer(terminal.get("collector_exit_code"), "collector_exit_code", allow_none=True)
        except (TypeError, ValueError):
            owner_finished = collector_started = collector_exit = None
        actual_terminal_ok = (
            actual_v6_binding and terminal.get("status") == "STOPPED"
            and terminal.get("exit_reason") == "COLLECTOR_EXIT_0"
            and collector_exit == 0
            and (self.runtime_interface_path is None or terminal.get("gate_supervisor_exit_code") == 0)
            and owner_finished is not None and collector_started is not None
            and owner_finished >= collector_started and owner_finished >= end_ep
            and self.owner_status_path is not None and self.owner_status_path.exists()
            and not active_mutating
        )
        owner_terminal_ok = synthetic_terminal_ok or actual_terminal_ok
        self.owner_terminal_status = str(terminal.get("status", "UNKNOWN"))
        if actual_v6_binding:
            all_inputs_present = bool(
                self.run_root and self.run_root.is_dir() and self.block_footers_path and self.eval_path
                and self.api_poll_path and self.sampling_gaps_path and self.source_manifest_path
                and self.collector_source_path and self.owner_status_path
                and self.execution_record_path and self.execution_record_path.exists()
                and self.runtime_interface_path and self.runtime_interface_path.exists()
                and self.owner_source_path and self.owner_source_path.exists()
            )
            if self.sampling_gaps_path and self.sampling_gaps_path.exists():
                all_inputs_present = all_inputs_present and self.sampling_gaps_path.stat().st_size == 0
        else:
            all_inputs_present = bool(self.block_footers_path and self.eval_path and self.api_poll_path and
                                      self.fill_events_path and self.summary_path and self.owner_status_path)

        # 5. Comprehensive window qualification
        is_qualified = (
            is_3h_duration
            and not mixed_run
            and not unqualified_run
            and missing_count == 0
            and continuity == 1.0
            and (parent_hash_chain_valid or header_footer_binding)
            and not duplicate_conflict
            and not consumer_lag_gap
            and not active_mutating
            and footer_complete
            and eval_matches
            and owner_terminal_ok
            and all_inputs_present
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
        elif consumer_lag_gap:
            verdict = "WINDOW_CONSUMER_LAG_GAP_EXCEEDED"
        elif missing_count > 0 or continuity < 1.0:
            verdict = f"WINDOW_INCOMPLETE_GAPS_DETECTED_{missing_count}_BLOCKS_MISSING"
        elif not parent_hash_chain_valid:
            verdict = ("PARENT_HASH_UNAVAILABLE_HEADER_FOOTER_SEQUENCE_VERIFIED" if header_footer_binding
                       else "PARENT_HASH_CHAIN_BROKEN_UNQUALIFIED")
        elif active_mutating:
            verdict = "MUTATING_STREAM_NOT_STATIONARY"
        elif not footer_complete:
            verdict = "FOOTER_COMPLETENESS_UNPROVEN"
        elif not eval_matches:
            verdict = "EVALUATION_PROVENANCE_MISMATCH_OR_MISSING"
        elif not owner_terminal_ok:
            verdict = "OWNER_TERMINAL_EVIDENCE_MISSING_OR_UNBOUND"
        elif not all_inputs_present:
            verdict = "REQUIRED_EVIDENCE_FILE_MISSING"
        else:
            verdict = "WINDOW_QUALIFIED_3H"

        res = WindowAuditResult(
            run_id=list(run_ids)[0] if len(run_ids) == 1 else "mixed_runs",
            source=("t009_packetresume_manifest_owner_runtime_interface" if actual_v6_binding and self.runtime_interface_path else
                    "t009_v6_manifest_owner_bound_runtime_evidence" if actual_v6_binding else "canonical_footers"),
            start_footer_epoch=start_ep,
            end_footer_epoch=end_ep,
            window_duration_seconds=duration,
            is_3h_duration_satisfied=is_3h_duration,
            is_window_qualified=is_qualified,
            exit_code_zero_only_insufficient=True,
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
            footer_completeness_proven=footer_complete,
            source_run_bound=(not mixed_run and not unqualified_run),
            evaluation_binding_proven=eval_matches,
            owner_terminal_bound=owner_terminal_ok,
            files_stable=not active_mutating,
            required_streams_present=all_inputs_present,
            invalid_input_count=len(self.invalid_input_rows),
            head_footer_binding_proven=header_footer_binding,
            parent_hash_chain_status=parent_hash_chain_status,
            owner_terminal_status=self.owner_terminal_status,
        )
        self.window_result = res
        return res

    def _validate_readonly_simulation(self, record: Optional[Dict[str, Any]], ev: Dict[str, Any],
                                      order_hash: str, block_number: int, block_hash: str,
                                      route_used: Any, quote_out: int, required_out: int,
                                      is_native: bool) -> Tuple[Optional[int], str, bool]:
        """Validate offline callback simulation; its result is never a cash/Fill claim."""
        unknown = (None, "SIMULATED_NET_UNKNOWN", False)
        if (not isinstance(record, dict) or not self.derived_run_id or not self.derived_source_id
                or self.owner_terminal_status != "STOPPED" or self._check_mutating_file()):
            return unknown
        if not is_native or quote_out <= 0 or not isinstance(route_used, str) or not route_used:
            return unknown
        if record.get("mode") != "READONLY_CALLBACK_SIMULATION" or record.get("chain_id") != 4663:
            return unknown
        try:
            record_block = validate_strict_integer(record.get("block_number"), "simulation_block")
            record_quote = validate_strict_integer(record.get("quote_output_raw"), "simulation_quote_output")
        except (TypeError, ValueError):
            return unknown
        record_order = record.get("order_hash")
        if not isinstance(record_order, str):
            return unknown
        if (record.get("run_id") != self.derived_run_id
                or record.get("source_id") != self.derived_source_id
                or record_order.lower() != order_hash.lower()
                or record_block != block_number
                or record.get("block_hash") != block_hash
                or record.get("route_used") != route_used
                or record.get("source_sha256") != self.derived_source_id
                or record.get("source_manifest_sha256") != sha256_path(self.source_manifest_path)):
            return unknown
        call = record.get("call_input")
        observations = record.get("observations")
        if not isinstance(call, dict) or not isinstance(observations, list):
            return unknown
        target = call.get("to")
        data = call.get("data")
        try:
            value = validate_strict_integer(call.get("value"), "simulation_call_value")
        except (TypeError, ValueError):
            return unknown
        if (not is_address20(target) or not isinstance(data, str) or not data.startswith("0x")
                or len(data) < 10 or len(data) % 2 != 0
                or any(c not in "0123456789abcdefABCDEF" for c in data[2:]) or value < 0):
            return unknown
        call_for_hash = {"to": target.lower(), "data": data.lower(), "value": value}
        if isinstance(call.get("from"), str):
            if not is_address20(call["from"]):
                return unknown
            call_for_hash["from"] = call["from"].lower()
        expected_call_hash = hashlib.sha256(
            json.dumps(call_for_hash, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if record.get("call_sha256") != expected_call_hash:
            return unknown
        seen_methods: Set[str] = set()
        gas_units: Optional[int] = None
        for observation in observations:
            if not isinstance(observation, dict):
                return unknown
            method = observation.get("method")
            req = observation.get("request")
            obs = observation.get("result")
            if method not in ("eth_call", "debug_traceCall", "eth_estimateGas") or not isinstance(req, dict) or not isinstance(obs, dict):
                return unknown
            try:
                request_value = validate_strict_integer(req.get("value"), "simulation_request_value")
            except (TypeError, ValueError):
                return unknown
            if (not isinstance(req.get("to"), str) or not isinstance(req.get("data"), str)
                    or observation.get("block_hash") != block_hash or req.get("blockHash") != block_hash
                    or req.get("requireCanonical") is not True or req.get("to", "").lower() != target.lower()
                    or req.get("data", "").lower() != data.lower()
                    or request_value != value):
                return unknown
            seen_methods.add(method)
            if method == "eth_call":
                ret = obs.get("return_data")
                if not isinstance(ret, str) or not ret.startswith("0x") or len(ret) < 4 or len(ret) % 2:
                    return unknown
            elif method == "debug_traceCall":
                if obs.get("failed") is not False:
                    return unknown
                try:
                    gas_units = validate_strict_integer(obs.get("gas_used"), "simulation_trace_gas")
                except (TypeError, ValueError):
                    return unknown
            elif method == "eth_estimateGas":
                try:
                    estimate = validate_strict_integer(obs.get("gas_estimate"), "simulation_estimated_gas")
                except (TypeError, ValueError):
                    return unknown
                if gas_units is not None and gas_units != estimate:
                    return unknown
                gas_units = estimate
        if "eth_call" not in seen_methods or not ({"debug_traceCall", "eth_estimateGas"} & seen_methods):
            return unknown
        if gas_units is None or gas_units <= 0 or record_quote != quote_out:
            return unknown
        fees = record.get("fee_components")
        if not isinstance(fees, dict):
            return unknown
        try:
            base = validate_strict_integer(fees.get("base_fee_per_gas_wei"), "simulation_base_fee")
            tip = validate_strict_integer(fees.get("priority_fee_per_gas_wei"), "simulation_priority_fee")
            max_fee = validate_strict_integer(fees.get("max_fee_per_gas_wei"), "simulation_max_fee")
            effective = validate_strict_integer(fees.get("effective_gas_price_wei"), "simulation_effective_gas_price")
            l1_fee = validate_strict_integer(fees.get("l1_data_fee_wei", 0), "simulation_l1_data_fee")
            total = validate_strict_integer(fees.get("total_fee_wei"), "simulation_total_fee")
        except (TypeError, ValueError):
            return unknown
        expected_effective = min(max_fee, base + tip)
        expected_total = gas_units * expected_effective + l1_fee
        if (base <= 0 or tip < 0 or max_fee <= 0 or effective != expected_effective
                or l1_fee < 0 or total != expected_total or total <= 0):
            return unknown
        gross = quote_out - required_out
        net = gross - total
        status = "SIMULATED_NET_POSITIVE" if net > 0 else (
            "SIMULATED_NET_NEGATIVE" if net < 0 else "SIMULATED_NET_ZERO")
        return net, status, True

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
                quote_comp_epoch = validate_strict_float_epoch(
                    ev.get("quote_completed_timestamp", ev.get("quote_completion_epoch")),
                    "quote_completion_epoch", allow_none=True)

                recv_firstseen = validate_strict_float_epoch(ev.get("receiver_firstseen_epoch"), "receiver_firstseen_epoch", allow_none=True)
                run_id = ev.get("run_id")

                t_in_raw = ev.get("input_token")
                t_out_raw = ev.get("output_token")
                if not t_in_raw or not t_out_raw:
                    raise ValueError(f"MISSING_TOKEN: input_token={t_in_raw}, output_token={t_out_raw}")
                for token_name, token_value in (("input_token", t_in_raw), ("output_token", t_out_raw)):
                    normalized = normalize_address(token_value)
                    if len(normalized) != 42 or not normalized.startswith("0x") or any(c not in "0123456789abcdef" for c in normalized[2:]):
                        raise ValueError(f"INVALID_ADDRESS: {token_name}")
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
                quote_proof = ev.get("quote_evidence")
                quote_proof_ok = (
                    isinstance(quote_proof, dict)
                    and isinstance(quote_proof.get("quote_id"), str) and bool(quote_proof.get("quote_id"))
                    and isinstance(quote_proof.get("source_id"), str) and bool(quote_proof.get("source_id"))
                    and isinstance(ev.get("run_id"), str) and bool(ev.get("run_id"))
                    and isinstance(ev.get("source_id"), str) and bool(ev.get("source_id"))
                    and quote_proof.get("run_id") == ev.get("run_id")
                    and quote_proof.get("source_id") == ev.get("source_id")
                    and quote_proof.get("order_hash") == oh
                    and validate_strict_float_epoch(quote_proof.get("completed_epoch"), "quote_completed_epoch", allow_none=True) == quote_comp_epoch
                    and is_hash32(quote_proof.get("block_hash"))
                    and quote_proof.get("block_hash") == ev.get("block_hash")
                    and validate_strict_integer(quote_proof.get("amount_out_raw"), "quote_amount_out_raw", allow_none=True) == quote_out
                )

                # DISCIPLINE: Quote status must be strictly verified.
                # If typed failure or missing reason exists, even if quote_out > 0, it must stay UNKNOWN!
                # Missing quote / sentinel 0 is UNKNOWN (non-negative, non-positive).
                if (not fail_reason and not missing_reason and quote_st_input is None and quote_out > 0):
                    # Preserve the historical scalar arithmetic while keeping quote identity unproven.
                    q_status = "QUOTE_IDENTITY_UNPROVEN"
                    scalar_residual = quote_out - req_out
                    is_gross_pos = scalar_residual > 0
                    scalar_str = f"{scalar_residual} raw units; quote identity proof missing"
                    curr_status = (
                        "SAME_CURRENCY_NATIVE_WEI_DIRECT_INTEGER_SUBTRACTION" if is_native else
                        "SAME_CURRENCY_TOKEN_UNITS_DIRECT_INTEGER_SUBTRACTION"
                    )
                elif fail_reason or missing_reason or quote_st_input != "VALID_QUOTE" or not quote_proof_ok:
                    if quote_out == 0 and (fail_reason == "NATIVE_WRAPPER_MISSING_PROOF" or missing_reason == "NATIVE_WRAPPER_MISSING_PROOF"):
                        q_status = "SENTINEL_MISSING_UNKNOWN"
                        scalar_str = "无法折算，原因是 quote 为 0 哨兵值 (sentinel missing)，缺少路由证明，状态为 Unknown"
                    else:
                        q_status = "TYPED_FAILURE_UNKNOWN"
                        scalar_str = f"无法折算，原因是报价状态/身份/来源/完成时刻证明缺失或失败 ({fail_reason or missing_reason or 'QUOTE_PROOF_UNKNOWN'})，状态为 Unknown"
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
                gas_proof = ev.get("callback_gas_evidence")
                gas_used = None
                gas_price = None
                has_cb_evidence = False
                if isinstance(gas_proof, dict):
                    receipt = gas_proof.get("receipt")
                    receipt = receipt if isinstance(receipt, dict) else {}
                    gas_used = validate_strict_integer(receipt.get("gasUsed"), "callback_gas_used", allow_none=True)
                    gas_price = validate_strict_integer(receipt.get("effectiveGasPrice"), "callback_effective_gas_price_wei", allow_none=True)
                    gas_tx = receipt.get("transactionHash")
                    gas_bh = receipt.get("blockHash")
                    gas_block = validate_strict_integer(receipt.get("blockNumber"), "callback_receipt_block", allow_none=True)
                    logs = receipt.get("logs")
                    callback_address = normalize_address(gas_proof.get("callback_address"))
                    event_topic = gas_proof.get("callback_event_topic0")
                    callback_log = isinstance(logs, list) and any(
                        isinstance(log, dict) and normalize_address(log.get("address")) == callback_address
                        and isinstance(log.get("topics"), list) and log.get("topics")
                        and log.get("topics")[0] == event_topic
                        for log in logs
                    )
                    has_cb_evidence = (
                        gas_proof.get("chain_id") == 4663
                        and gas_proof.get("evidence_kind") == "OUR_CALLBACK_RECEIPT"
                        and gas_proof.get("run_id") == ev.get("run_id")
                        and gas_proof.get("source_id") == ev.get("source_id")
                        and isinstance(ev.get("run_id"), str) and bool(ev.get("run_id"))
                        and isinstance(ev.get("source_id"), str) and bool(ev.get("source_id"))
                        and gas_block is not None and gas_block >= 0
                        and is_hash32(gas_tx) and is_hash32(gas_bh)
                        and not isinstance(receipt.get("status"), bool)
                        and receipt.get("status") in (1, "0x1")
                        and gas_used is not None and gas_used > 0
                        and gas_price is not None and gas_price > 0
                        and gas_used * gas_price == proven_gas
                        and is_address20(gas_proof.get("callback_address"))
                        and callback_address != NATIVE_TOKEN_ZERO
                        and isinstance(event_topic, str) and len(event_topic) == 66 and callback_log
                        and any(isinstance(log, dict) and isinstance(log.get("topics"), list)
                                and oh.lower() in [str(topic).lower() for topic in log.get("topics", [])]
                                for log in (logs if isinstance(logs, list) else []))
                    )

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
                elif not has_cb_evidence:
                    gas_st = "GAS_UNMEASURED"
                    net_status = "UNKNOWN_NO_CALLBACK_GAS_EVIDENCE"
                    net_residual = None
                else:
                    gas_st = "PROVEN_GAS_MEASURED"
                    # Gas is measured; calculate net based on currency match
                    if q_status != "VALID_QUOTE":
                        net_status = "UNKNOWN_QUOTE_IDENTITY_UNPROVEN"
                        net_residual = None
                    elif not is_gross_pos or scalar_residual is None:
                        net_status = "NET_NEGATIVE" if (scalar_residual is not None and scalar_residual < 0) else "NET_UNKNOWN"
                        net_residual = None
                    elif is_native:
                        # Same currency native asset in wei, bound to this chain's proof.
                        net_residual = scalar_residual - proven_gas
                        if net_residual > 0:
                            net_status = "NET_POSITIVE_PROVEN"
                        else:
                            net_status = "NET_NEGATIVE_GAS_EXCEEDS_GROSS"
                    else:
                        # Non-native ERC20 token output: currency mismatch!
                        # Gross is in token units, gas is in wei.
                        # Strictly requires trusted token-to-ETH exchange rate proof.
                        fx_proof = ev.get("fx_proof")
                        decimals = validate_strict_integer(ev.get("output_token_decimals"), "output_token_decimals", allow_none=True)
                        proof_decimals = validate_strict_integer(fx_proof.get("token_decimals"), "fx_token_decimals", allow_none=True) if isinstance(fx_proof, dict) else None
                        fx_rate_num = validate_strict_integer(fx_proof.get("rate_wei_numerator"), "fx_rate_wei_numerator", allow_none=True) if isinstance(fx_proof, dict) else None
                        fx_rate_den = validate_strict_integer(fx_proof.get("rate_token_denominator"), "fx_rate_token_denominator", allow_none=True) if isinstance(fx_proof, dict) else None
                        fx_proven = (
                            isinstance(fx_proof, dict)
                            and fx_proof.get("chain_id") == 4663
                            and normalize_address(fx_proof.get("token_address")) == t_out
                            and proof_decimals == decimals
                            and decimals is not None and 0 <= decimals <= 36
                            and fx_rate_num is not None and fx_rate_num > 0
                            and fx_rate_den is not None and fx_rate_den > 0
                            and fx_proof.get("block_hash") == bh
                            and fx_proof.get("source_id") == (quote_proof.get("source_id") if isinstance(quote_proof, dict) else None)
                            and isinstance(fx_proof.get("proof_id"), str) and bool(fx_proof.get("proof_id"))
                            and any(record.get("proof_id") == fx_proof.get("proof_id") and
                                    record.get("token_address") == fx_proof.get("token_address") and
                                    record.get("block_hash") == fx_proof.get("block_hash") and
                                    record.get("source_id") == fx_proof.get("source_id")
                                    for record in self.fx_records)
                        )
                        if not fx_proven:
                            net_status = "NET_UNKNOWN_CURRENCY_MISMATCH_NO_FX_PROOF"
                            net_residual = None
                        else:
                            # Convert token raw units to wei using explicit token decimals.
                            token_val_wei = (scalar_residual * fx_rate_num) // (fx_rate_den * (10 ** decimals))
                            net_residual = token_val_wei - proven_gas
                            if net_residual > 0:
                                net_status = "NET_POSITIVE_PROVEN"
                            else:
                                net_status = "NET_NEGATIVE_GAS_EXCEEDS_GROSS"

                # Fill timing causality check
                simulation_record = self.simulation_records.get((oh.lower(), blk))
                sim_net_residual, sim_net_status, sim_proof_ok = self._validate_readonly_simulation(
                    simulation_record, ev, oh, blk, bh, ev.get("route_used"), quote_out, req_out, is_native
                )
                fill_info = self.fill_records.get(oh)
                fill_epoch = None
                fill_blk = None
                fill_block_timestamp = None
                fill_proven = False
                timing_status = "NO_FILL_RECORDED_UNKNOWN"
                can_claim = False
                fill_observation_epoch = None
                fill_time_precision = "UNKNOWN"

                if ev.get("on_chain_fill_detected") is True:
                    fill_observation_epoch = validate_strict_float_epoch(
                        ev.get("fill_timestamp"), "fill_observation_epoch", allow_none=True)
                    fill_time_precision = "RECEIPT_OBSERVATION_ONLY_NO_MINED_EVENT_TIME"
                    timing_status = "FILL_OBSERVED_RECEIPT_TIME_IS_NOT_MINED_TIME"

                if fill_info:
                    fill_tx = fill_info.get("fill_tx_hash") or fill_info.get("transaction_hash")
                    receipt = fill_info.get("receipt")
                    receipt = receipt if isinstance(receipt, dict) else {}
                    fill_tx = receipt.get("transactionHash", fill_tx)
                    fill_epoch = validate_strict_float_epoch(fill_info.get("receipt_completion_epoch"), "receipt_completion_epoch", allow_none=True)
                    fill_blk = validate_strict_integer(receipt.get("blockNumber"), "fill_block", allow_none=True)
                    fill_bh = receipt.get("blockHash")
                    fill_observation_epoch = fill_epoch
                    fill_time_precision = "RECEIPT_COMPLETION_OBSERVATION"
                    linked_footer = next((f for f in self.footers if f.block_number == fill_blk
                                          and f.block_hash == fill_bh), None)
                    if linked_footer is not None:
                        fill_block_timestamp = linked_footer.block_timestamp
                    logs = receipt.get("logs")
                    log_index = None
                    fill_log_ok = False
                    fill_contract = normalize_address(fill_info.get("fill_contract_address"))
                    fill_topic = fill_info.get("fill_event_topic0")
                    if isinstance(logs, list):
                        for log in logs:
                            if not isinstance(log, dict):
                                continue
                            li = validate_strict_integer(log.get("logIndex"), "fill_log_index", allow_none=True)
                            topics = log.get("topics")
                            if (li is not None and isinstance(topics, list) and len(topics) > 0
                                    and normalize_address(log.get("address")) == fill_contract
                                    and is_hash32(fill_topic) and str(topics[0]).lower() == fill_topic.lower()
                                    and oh.lower() in [str(t).lower() for t in topics]):
                                log_index = li
                                fill_log_ok = True
                                break
                    receipt_status = receipt.get("status")
                    # A Fill identity needs an actual successful receipt and its matching log location.
                    if (is_hash32(fill_tx) and is_hash32(fill_bh)
                            and not isinstance(receipt_status, bool)
                            and receipt_status in (1, "0x1") and fill_log_ok and log_index is not None and log_index >= 0
                            and is_address20(fill_info.get("fill_contract_address"))
                            and fill_contract != NATIVE_TOKEN_ZERO and fill_epoch is not None and fill_blk is not None
                            and fill_info.get("run_id") == ev.get("run_id")
                            and fill_info.get("source_id") == ev.get("source_id")
                            and isinstance(ev.get("run_id"), str) and bool(ev.get("run_id"))
                            and isinstance(ev.get("source_id"), str) and bool(ev.get("source_id"))):
                        fill_proven = True
                        # CAUSALITY: quote completion must precede fill
                        if quote_comp_epoch is not None and fill_epoch is not None and quote_comp_epoch >= fill_epoch:
                            timing_status = "QUOTE_NOT_BEFORE_FILL_RECEIPT_OBSERVATION"
                        elif fill_blk is None:
                            timing_status = "FILL_BLOCK_UNKNOWN"
                        elif blk >= fill_blk:
                            timing_status = "SAME_OR_LATER_BLOCK_INTRA_BLOCK_ORDER_UNKNOWN"
                        elif quote_comp_epoch is not None and fill_epoch is not None:
                                timing_status = "QUOTE_PRECEDED_FILL_CAUSALLY_VALID"
                                if net_status == "NET_POSITIVE_PROVEN" and net_residual is not None and net_residual > 0:
                                    can_claim = True
                        else:
                            timing_status = "QUOTE_OR_FILL_OBSERVATION_TIME_MISSING_UNKNOWN"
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
                    fill_observation_epoch=fill_observation_epoch,
                    fill_block_timestamp=fill_block_timestamp,
                    fill_event_time_precision=fill_time_precision,
                    simulated_net_residual_wei=sim_net_residual,
                    simulated_net_status=sim_net_status,
                    simulation_evidence_proven=sim_proof_ok,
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
            proven_net_rows = [r for r in rows if r.net_residual_raw is not None and
                               r.net_profit_status in ("NET_POSITIVE_PROVEN", "NET_NEGATIVE_GAS_EXCEEDS_GROSS")]
            best_net = max((r.net_residual_raw for r in proven_net_rows), default=None)

            has_valid_q = any(r.quote_status == "VALID_QUOTE" for r in rows)
            is_gross_pos = any(r.is_gross_positive for r in rows)
            timing_ok = any(r.timing_causality_status == "QUOTE_PRECEDED_FILL_CAUSALLY_VALID" for r in rows)
            gas_measured = any(r.gas_status == "PROVEN_GAS_MEASURED" for r in rows)
            simulated_rows = [r for r in rows if r.simulation_evidence_proven and r.simulated_net_residual_wei is not None]
            best_simulated_net = max((r.simulated_net_residual_wei for r in simulated_rows), default=None)
            simulated_status = (
                "SIMULATED_NET_POSITIVE" if best_simulated_net is not None and best_simulated_net > 0 else
                "SIMULATED_NET_NEGATIVE" if best_simulated_net is not None and best_simulated_net < 0 else
                "SIMULATED_NET_ZERO" if best_simulated_net == 0 else "SIMULATED_NET_UNKNOWN"
            )
            eligibility_records = [e for e in self.raw_eval_records if e.get("order_hash") == oh]
            is_eligible = any(
                isinstance(e.get("eligibility_evidence"), dict)
                and e["eligibility_evidence"].get("status") == "ELIGIBLE"
                and e["eligibility_evidence"].get("run_id") == e.get("run_id")
                and isinstance(e["eligibility_evidence"].get("source_id"), str)
                and bool(e["eligibility_evidence"].get("source_id"))
                for e in eligibility_records
            )

            # Unviability verdict
            if is_net_claim:
                unviability = "POSITIVE"
            elif all(r.quote_status in ("SENTINEL_MISSING_UNKNOWN", "TYPED_FAILURE_UNKNOWN", "QUOTE_NON_POSITIVE_UNKNOWN") for r in rows):
                unviability = "UNKNOWN_NOT_UNVIABLE"
            elif all(r.gas_status == "GAS_UNMEASURED" for r in rows):
                unviability = "UNKNOWN_NOT_UNVIABLE"
            elif all(r.net_profit_status in ("NET_UNKNOWN_CURRENCY_MISMATCH_NO_FX_PROOF", "UNKNOWN_GAS_UNMEASURED_NOT_UNVIABLE") for r in rows):
                unviability = "UNKNOWN_NOT_UNVIABLE"
            elif all(r.net_profit_status in ("NET_NEGATIVE", "NET_NEGATIVE_GAS_EXCEEDS_GROSS") for r in rows):
                unviability = "NEGATIVE"
            else:
                unviability = "UNKNOWN_NOT_UNVIABLE"

            self.order_summaries[oh] = OrderNetEVSummary(
                order_hash=oh,
                eval_count=eval_count,
                best_gross_residual_raw=best_gross,
                best_net_residual_raw=best_net,
                best_eval_index=rows[0].eval_index if rows else None,
                is_eligible=is_eligible,
                has_valid_quote=has_valid_q,
                is_gross_positive=is_gross_pos,
                is_net_claimable=is_net_claim,
                timing_causality_verified=timing_ok,
                gas_measured=gas_measured,
                unviability_verdict=unviability,
                best_simulated_net_residual_wei=best_simulated_net,
                simulated_net_status=simulated_status,
            )

    def calculate_denominators(self) -> Dict[str, DenominatorTier]:
        """Compute all 5 deduplicated denominator tiers and evaluate DEGENERATE for each."""
        # 1. API unique orders
        api_order_hashes: Set[str] = set()
        for r in self.raw_api_records:
            metadata = r.get("metadata", {})
            if not isinstance(metadata, dict):
                continue
            for s in metadata.get("order_summaries", []):
                if not isinstance(s, dict):
                    continue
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
        window_res = self.verify_window_and_provenance()
        denominators = self.calculate_denominators()

        # Opportunities / h and Net $ / h closure
        is_window_qualified_3h = window_res.is_window_qualified
        dur_h = (window_res.window_duration_seconds / 3600.0) if window_res.window_duration_seconds > 0 else 0.0

        n_net_claim = denominators["unique_net_claimable_orders"].total_count
        n_eligible = denominators["unique_eligible_orders"].total_count

        total_eval = len(self.validated_rows)
        unmeasured_gas_count = sum(1 for r in self.validated_rows if r.gas_status == "GAS_UNMEASURED")
        sentinel_count = sum(1 for r in self.validated_rows if r.quote_status == "SENTINEL_MISSING_UNKNOWN")
        gross_pos = sum(1 for o in self.order_summaries.values() if o.is_gross_positive)
        gross_neg = sum(1 for o in self.order_summaries.values()
                        if o.best_gross_residual_raw is not None and o.best_gross_residual_raw < 0)
        net_neg = sum(1 for o in self.order_summaries.values() if o.unviability_verdict == "NEGATIVE")
        gross_unk = sum(1 for o in self.order_summaries.values() if o.unviability_verdict == "UNKNOWN_NOT_UNVIABLE")
        simulated_positive = sum(1 for o in self.order_summaries.values() if o.simulated_net_status == "SIMULATED_NET_POSITIVE")
        simulated_negative = sum(1 for o in self.order_summaries.values() if o.simulated_net_status == "SIMULATED_NET_NEGATIVE")
        simulated_unknown = sum(1 for o in self.order_summaries.values() if o.simulated_net_status == "SIMULATED_NET_UNKNOWN")

        if not is_window_qualified_3h:
            opps_per_h_str = f"无法折算，原因是窗口未获完整合格认证 ({window_res.window_verdict})"
            net_dollars_per_h_str = f"无法折算，原因是窗口未获完整合格认证 ({window_res.window_verdict})"
        elif denominators["unique_eligible_orders"].is_degenerate:
            tier = denominators["unique_eligible_orders"]
            opps_per_h_str = f"无法折算，原因是开放期 eligible 分母 DEGENERATE: n={tier.total_count}, 阈值={DEGENERATE_SAMPLE_THRESHOLD}, 差值={tier.total_count - DEGENERATE_SAMPLE_THRESHOLD}"
            net_dollars_per_h_str = f"无法折算，原因是开放期 eligible 分母 DEGENERATE: n={tier.total_count}, 阈值={DEGENERATE_SAMPLE_THRESHOLD}, 差值={tier.total_count - DEGENERATE_SAMPLE_THRESHOLD}"
        else:
            opps_per_h = (n_eligible / dur_h) if dur_h > 0 else None
            if opps_per_h is None:
                opps_per_h_str = "无法折算，原因是有效窗口小时数为 0"
            else:
                opps_per_h_str = f"{opps_per_h:.2f} 订单/小时 (n={n_eligible}, 小时={dur_h:.6f})"
            unknown_net = sum(1 for o in self.order_summaries.values() if o.unviability_verdict == "UNKNOWN_NOT_UNVIABLE")
            net_tier = denominators["unique_net_claimable_orders"]
            eth_usd = next((r for r in self.fx_records
                if r.get("asset") == "ETH/USD"
                and isinstance(r.get("rate_usd_per_eth"), (int, float))
                and not isinstance(r.get("rate_usd_per_eth"), bool)
                and math.isfinite(float(r["rate_usd_per_eth"])) and float(r["rate_usd_per_eth"]) > 0
                and isinstance(r.get("proof_id"), str) and bool(r.get("proof_id"))
                and isinstance(r.get("source_id"), str) and bool(r.get("source_id"))
                and r.get("chain_id") == 4663
                and isinstance(r.get("as_of_epoch"), (int, float)) and not isinstance(r.get("as_of_epoch"), bool)
                and math.isfinite(float(r["as_of_epoch"]))
                and window_res.start_footer_epoch <= float(r["as_of_epoch"]) <= window_res.end_footer_epoch
                and r.get("canonical_block_hash") in {f.block_hash for f in self.footers}), None)
            if net_tier.is_degenerate:
                net_dollars_per_h_str = f"无法折算，原因是净利可认证分母 DEGENERATE: n={net_tier.total_count}, 阈值={DEGENERATE_SAMPLE_THRESHOLD}, 差值={net_tier.total_count - DEGENERATE_SAMPLE_THRESHOLD}"
            elif unknown_net:
                net_dollars_per_h_str = f"无法折算，原因是 {unknown_net}/{len(self.order_summaries)} 个 eval 订单净利状态 Unknown"
            elif eth_usd is None:
                net_dollars_per_h_str = "无法折算，原因是缺少与本窗口 canonical block hash 绑定的 ETH/USD FX proof"
            elif any(o.best_net_residual_raw is None for o in self.order_summaries.values()):
                net_dollars_per_h_str = "无法折算，原因是至少一个订单缺少可认证净利数值"
            elif dur_h <= 0:
                net_dollars_per_h_str = "无法折算，原因是有效窗口小时数为 0"
            else:
                net_total_wei = sum(o.best_net_residual_raw or 0 for o in self.order_summaries.values())
                usd_rate = float(eth_usd["rate_usd_per_eth"])
                net_usd_total = (net_total_wei / (10 ** 18)) * usd_rate
                net_usd_per_h = net_usd_total / dur_h
                net_dollars_per_h_str = f"{net_usd_per_h:.6f} USD/hour; net_wei={net_total_wei}; hours={dur_h:.6f}; ETH/USD={usd_rate}; proof={eth_usd['proof_id']}"

        # Check prohibitions
        prohibitions = {
            "prohibit_zero_gas_fee_adhered": not any(
                r.gas_status == "GAS_UNMEASURED" and r.can_claim_net_positive for r in self.validated_rows
            ),
            "prohibit_competitor_gas_borrowing_adhered": not any(
                r.gas_status == "COMPETITOR_GAS_BORROWED_PROHIBITED" for r in self.validated_rows
            ),
            "prohibit_receiver_firstseen_substitution_adhered": all(
                r.quote_completion_epoch is None or r.quote_completion_epoch != r.receiver_firstseen_epoch
                for r in self.validated_rows
            ),
            "prohibit_mixed_run_adhered": not window_res.mixed_run_detected,
            "prohibit_exit_zero_only_certification_adhered": window_res.exit_code_zero_only_insufficient,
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
            f"gas_unmeasured_rows={sum(1 for r in self.validated_rows if r.gas_status == 'GAS_UNMEASURED')}",
            f"gross_scalar_negative_orders={gross_neg}",
            f"net_negative_orders={net_neg}",
            f"net_unknown_orders={gross_unk}",
            f"simulated_net_positive_orders={simulated_positive}",
            f"simulated_net_negative_orders={simulated_negative}",
            f"simulated_net_unknown_orders={simulated_unknown}",
            f"footer_complete={window_res.footer_completeness_proven}",
            f"source_run_bound={window_res.source_run_bound}",
            f"evaluation_bound={window_res.evaluation_binding_proven}",
            f"owner_terminal_bound={window_res.owner_terminal_bound}",
            f"files_stable={window_res.files_stable}",
            f"invalid_input_rows={window_res.invalid_input_count}",
            f"amm_math_unproven_rows={sum(1 for r in self.validated_rows if r.amm_quote_replication_status != 'PROVEN')}",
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

        summary = FinalEVSummary(
            schema_version="t009_final_ev_v1.0",
            generated_epoch=time.time(),
            window=window_res,
            denominators=denominators,
            gross_positive_orders_count=gross_pos,
            gross_negative_orders_count=gross_neg,
            gross_unknown_orders_count=gross_unk,
            net_claimable_orders_count=n_net_claim,
            net_unviable_orders_count=net_neg,
            net_unknown_orders_count=gross_unk,
            simulated_net_positive_orders_count=simulated_positive,
            simulated_net_negative_orders_count=simulated_negative,
            simulated_net_unknown_orders_count=simulated_unknown,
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
    lines.append("# T009 真实新窗口净 EV 严格汇总器审计与准备报告")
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
    lines.append(f"- **父哈希证据状态**: `{w.parent_hash_chain_status}`；head/footer 同高同 hash 绑定=`{w.head_footer_binding_proven}`")
    lines.append(f"- **Owner 终态**: `{w.owner_terminal_status}`")
    lines.append(f"- **混 Run 跨版本拼装拦截**: `{'检测到混 Run 拼装 (违规)' if w.mixed_run_detected else '严格单一 Run 归属 (遵守)'}`")
    lines.append(f"- **来源 Run ID 资格**: `{'默认/Legacy/未指定 (不合格)' if w.unqualified_run_source_detected else ('已绑定单一来源/Run' if w.source_run_bound else '来源/Run未完整绑定')}`")
    lines.append(f"- **资格绑定向量**: footer_complete=`{w.footer_completeness_proven}`; source_run=`{w.source_run_bound}`; eval_to_footer=`{w.evaluation_binding_proven}`; owner_terminal=`{w.owner_terminal_bound}`; files_stable=`{w.files_stable}`; required_streams=`{w.required_streams_present}`; invalid_rows=`{w.invalid_input_count}`")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 2. 五层去重分母与退化 (DEGENERATE) 独立判定")
    lines.append("")
    lines.append("| 分母层级 | 定义说明 | 唯一订单去重数 | 退化状态 (DEGENERATE) | 退化判据原因 |")
    lines.append("| :--- | :--- | :--- | :--- | :--- |")

    for k, tier in summary.denominators.items():
        deg_label = f"DEGENERATE (n={tier.total_count}, threshold={DEGENERATE_SAMPLE_THRESHOLD}, delta={tier.total_count - DEGENERATE_SAMPLE_THRESHOLD})" if tier.is_degenerate else f"INCLUDED (n={tier.total_count}, threshold={DEGENERATE_SAMPLE_THRESHOLD}, delta={tier.total_count - DEGENERATE_SAMPLE_THRESHOLD})"
        lines.append(f"| `{k}` | {tier.name} | `{tier.total_count}` | {deg_label} | {tier.degeneracy_reason} |")

    lines.append("")
    lines.append("> [!IMPORTANT]")
    lines.append("> **第一性原理与退化纪律**：DEGENERATE 必须针对各自分母单独考量，不得将 API 粗样本与最终净收益分母混淆。")
    lines.append(f"> 当前 DEGENERATE 分母数为 `{sum(1 for tier in summary.denominators.values() if tier.is_degenerate)}` / `{len(summary.denominators)}`；每项按自己的 n 与阈值 `{DEGENERATE_SAMPLE_THRESHOLD}` 比较，退化项不计入汇总裁决。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 3. 净收益因果闭合与每小时指标计算")
    lines.append("")
    lines.append(f"- **开放机会数 / 小时**: `{summary.opportunities_per_hour_str}`")
    lines.append(f"- **净收益 ($) / 小时**: `{summary.net_dollars_per_hour_str}`")
    lines.append(f"- **净利可认领订单数**: `{summary.net_claimable_orders_count}` 个（严格执行 quote 完成时刻早于实际 Fill 时刻，且 Gas 已测定）")
    lines.append(f"- **毛利正订单数**: `{summary.gross_positive_orders_count}` 个")
    lines.append(f"- **记录毛利差为负的订单数**: `{summary.gross_negative_orders_count}` 个")
    lines.append(f"- **净利确定为负的订单数**: `{summary.net_unviable_orders_count}` 个")
    lines.append(f"- **净利 Unknown 的订单数**: `{summary.net_unknown_orders_count}` 个")
    lines.append(f"- **只读 callback 模拟净利**: SIMULATED_NET 正 `{summary.simulated_net_positive_orders_count}`、负 `{summary.simulated_net_negative_orders_count}`、Unknown `{summary.simulated_net_unknown_orders_count}`；该栏不是实际现金成交")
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
    lines.append(f"> 本裁决由数据判据拼装：毛利负 `{summary.gross_negative_orders_count}`，净利负 `{summary.net_unviable_orders_count}`，净利未知 `{summary.net_unknown_orders_count}`。负或未知结果均可接受。")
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
    parser.add_argument("--summary-file", type=Path, help="Path to run summary carrying owner terminal evidence")
    parser.add_argument("--owner-status-file", type=Path, help="JSON owner process terminal evidence")
    parser.add_argument("--source-manifest-file", type=Path, help="Deployed collector source_manifest.json")
    parser.add_argument("--execution-record-file", type=Path, help="Owner capture/runtime execution record")
    parser.add_argument("--collector-source-file", type=Path, help="Exact deployed t009_shadowfiller.py source")
    parser.add_argument("--runtime-interface-file", type=Path, help="Packetresume runtime_interface.json contract")
    parser.add_argument("--owner-source-file", type=Path, help="Exact deployed t009_nodeactivate_owner.py source")
    parser.add_argument("--run-root", type=Path, help="Frozen local copy of the collector run directory")
    parser.add_argument("--sampling-gaps-file", type=Path, help="Collector sampling_gaps.jsonl")
    parser.add_argument("--simulation-file", type=Path, help="READONLY_CALLBACK_SIMULATION evidence JSONL")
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
        owner_status_path=args.owner_status_file,
        source_manifest_path=args.source_manifest_file,
        execution_record_path=args.execution_record_file,
        collector_source_path=args.collector_source_file,
        run_root=args.run_root,
        sampling_gaps_path=args.sampling_gaps_file,
        simulation_path=args.simulation_file,
        runtime_interface_path=args.runtime_interface_file,
        owner_source_path=args.owner_source_file,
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
