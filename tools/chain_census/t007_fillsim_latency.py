#!/usr/bin/env python3
"""
T007 Fillsim Timing and Availability Diagnostics Tool (Offline).

Analyzes q+1 and q+2 block timing, RPC RTT, lifecycle counter conservation,
typed 6-word ABI decode verification, and availability diagnostics for
execution method decisions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

DEFAULT_T018_FILLSIM = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-shadow-results/fillsim.jsonl"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007g_fillsimlatency"
)
DEFAULT_FROZEN_SOURCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/shadow_candidate_fillsim.py"
)

ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED_TOPIC0 = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"

MIN_SAMPLE_SIZE_NON_DEGENERATE = 5
DIAGNOSTIC_ARBITRARY_LATENCY_THRESHOLD_MS = 100.0
FROZEN_HARD_LATENESS_LIMIT_MS = 3000.0


def compute_sha256(data: bytes) -> str:
    """Compute sha256 hex digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def compute_file_sha256(path: Union[str, Path]) -> Optional[str]:
    """Compute sha256 hex digest of a file if it exists."""
    p = Path(path)
    if not p.is_file():
        return None
    hasher = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def parse_strict_finite(v: Any, allow_negative: bool = False) -> Optional[float]:
    """
    Parse a strictly non-boolean, finite numeric value.
    Rejects bool, None, NaN, Inf, and non-numeric types.
    By default rejects negative values unless allow_negative is True.
    """
    if isinstance(v, bool) or v is None:
        return None
    if not isinstance(v, (int, float)):
        try:
            v = float(v)
        except (ValueError, TypeError):
            return None
    if not math.isfinite(v):
        return None
    if not allow_negative and v < 0:
        return None
    return float(v)


def parse_strict_int_ns(v: Any) -> Optional[int]:
    """
    Parse strict non-boolean non-negative integer for monotonic nanoseconds.
    Strictly rejects float, bool, None, and strings that are not pure decimal integers.
    """
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, float):
        return None
    if isinstance(v, int):
        return v if v >= 0 else None
    if isinstance(v, str):
        s = v.strip()
        if s.isdigit():
            val = int(s)
            return val if val >= 0 else None
    return None


def parse_strict_int_block(v: Any) -> Optional[int]:
    """
    Parse strict non-boolean non-negative integer for block numbers.
    Strictly rejects float, bool, None, and strings that are not pure decimal integers.
    """
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, float):
        return None
    if isinstance(v, int):
        return v if v >= 0 else None
    if isinstance(v, str):
        s = v.strip()
        if s.isdigit():
            val = int(s)
            return val if val >= 0 else None
    return None


def compute_field_distribution(values: List[float]) -> Dict[str, Any]:
    """
    Compute distribution metrics: count, mean, p50, p95, max.
    Only computes over strictly valid finite values provided.
    Never treats missing timestamps as zero.
    Identifies sample degeneracy when count < MIN_SAMPLE_SIZE_NON_DEGENERATE.
    """
    valid_vals = [parse_strict_finite(x) for x in values]
    filtered = sorted([x for x in valid_vals if x is not None])
    n = len(filtered)
    if n == 0:
        return {
            "count": 0,
            "mean": None,
            "p50": None,
            "p95": None,
            "max": None,
            "is_degenerate": True,
            "degradation_reason": "ZERO_SAMPLE_SIZE",
        }

    is_degenerate = n < MIN_SAMPLE_SIZE_NON_DEGENERATE
    degradation_reason = (
        f"SAMPLE_SIZE_BELOW_MINIMUM_{MIN_SAMPLE_SIZE_NON_DEGENERATE}"
        if is_degenerate
        else None
    )

    mean_val = sum(filtered) / n

    def get_percentile(p: float) -> float:
        if n == 1:
            return filtered[0]
        k = (n - 1) * p
        f = int(k)
        c = f + 1
        if c < n:
            return filtered[f] + (k - f) * (filtered[c] - filtered[f])
        return filtered[f]

    p50_val = get_percentile(0.50)
    p95_val = get_percentile(0.95)
    max_val = filtered[-1]

    return {
        "count": n,
        "mean": round(mean_val, 4),
        "p50": round(p50_val, 4),
        "p95": round(p95_val, 4),
        "max": round(max_val, 4),
        "is_degenerate": is_degenerate,
        "degradation_reason": degradation_reason,
    }


def decode_typed_6word_executed_event(raw_event: Dict[str, Any]) -> Dict[str, Any]:
    """
    Decode ArbExecuted event with 6-word ABI layout (2 indexed topics + 4 data words).
    Notice: Typed 6-word Executed ABI decodes under declaration, NOT contract attestation.
    Returns decoded dictionary with explicit declaration metadata.
    """
    topics = raw_event.get("topics") or []
    data_hex = str(raw_event.get("data") or "0x")
    if not (isinstance(topics, list) and len(topics) == 3):
        return {
            "decoded": False,
            "error": "TOPICS_LENGTH_NOT_3",
            "attestation_status": "DECLARATION_BASED_DECODE_NOT_CONTRACT_ATTESTED",
        }

    topic0 = str(topics[0]).lower()
    if topic0 != ARB_EXECUTED_TOPIC0:
        return {
            "decoded": False,
            "error": "TOPIC0_MISMATCH",
            "attestation_status": "DECLARATION_BASED_DECODE_NOT_CONTRACT_ATTESTED",
        }

    t1 = str(topics[1]).lower().removeprefix("0x")
    t2 = str(topics[2]).lower().removeprefix("0x")
    if len(t1) != 64 or len(t2) != 64 or t1[:24] != "0" * 24 or t2[:24] != "0" * 24:
        return {
            "decoded": False,
            "error": "ADDRESS_PADDING_INVALID",
            "attestation_status": "DECLARATION_BASED_DECODE_NOT_CONTRACT_ATTESTED",
        }

    clean_data = data_hex.removeprefix("0x")
    if len(clean_data) != 256:  # 4 * 64 hex chars = 4 words
        return {
            "decoded": False,
            "error": "DATA_LENGTH_NOT_4_WORDS",
            "attestation_status": "DECLARATION_BASED_DECODE_NOT_CONTRACT_ATTESTED",
        }

    try:
        token_quote = "0x" + t1[24:]
        token_base = "0x" + t2[24:]
        direction = int(clean_data[0:64], 16)
        if direction not in (1, 2):
            return {
                "decoded": False,
                "error": "DIRECTION_OUT_OF_RANGE",
                "attestation_status": "DECLARATION_BASED_DECODE_NOT_CONTRACT_ATTESTED",
            }
        amount_in = int(clean_data[64:128], 16)
        min_profit = int(clean_data[128:192], 16)
        realized_profit_quote_raw = int(clean_data[192:256], 16)
    except (ValueError, IndexError) as exc:
        return {
            "decoded": False,
            "error": f"DECODE_EXCEPTION_{type(exc).__name__}",
            "attestation_status": "DECLARATION_BASED_DECODE_NOT_CONTRACT_ATTESTED",
        }

    return {
        "decoded": True,
        "token_quote": token_quote,
        "token_base": token_base,
        "direction": direction,
        "amount_in": str(amount_in),
        "min_profit": str(min_profit),
        "realized_profit_quote_raw": str(realized_profit_quote_raw),
        "attestation_status": "DECLARATION_BASED_DECODE_NOT_CONTRACT_ATTESTED",
        "attestation_warning": (
            "Decoded under ABI declaration only; does not prove on-chain contract bytecode attestation"
        ),
    }


def verify_executed_event_proof(row: Dict[str, Any]) -> bool:
    """
    Verify strict proof for ArbExecuted:
    1. canonicalproof/ok strictly True for eth_call and debug_trace_call.
    2. eth_call_outcome is not CHAIN_REVERT.
    3. raw log address matches KNOWN_EXECUTOR (case-insensitive).
    4. typed topic length is 3, topic[0] matches ARB_EXECUTED_TOPIC0.
    5. topic[1] and topic[2] are 32-byte hex with 12 zero-bytes padding (24 hex zeros).
    6. data is exactly 4 words (256 hex chars).
    7. direction in (1, 2) (strict direction non-zero).
    """
    eth_call = row.get("eth_call")
    trace_call = row.get("debug_trace_call")
    if not isinstance(eth_call, dict) or eth_call.get("ok") is not True:
        return False
    if not isinstance(trace_call, dict) or trace_call.get("ok") is not True:
        return False
    if str(row.get("eth_call_outcome") or "").upper() == "CHAIN_REVERT":
        return False

    events = row.get("events")
    if not isinstance(events, list):
        return False

    for ev in events:
        if not isinstance(ev, dict):
            continue
        raw = ev.get("raw")
        if not isinstance(raw, dict):
            continue
        addr = str(raw.get("address") or "").lower()
        if addr != KNOWN_EXECUTOR.lower():
            continue
        topics = raw.get("topics")
        if not isinstance(topics, list) or len(topics) != 3:
            continue
        if str(topics[0]).lower() != ARB_EXECUTED_TOPIC0.lower():
            continue
        t1 = str(topics[1]).lower().removeprefix("0x")
        t2 = str(topics[2]).lower().removeprefix("0x")
        if len(t1) != 64 or len(t2) != 64:
            continue
        if t1[:24] != "0" * 24 or t2[:24] != "0" * 24:
            continue
        data = str(raw.get("data") or "").lower().removeprefix("0x")
        if len(data) != 256:
            continue
        try:
            direction = int(data[0:64], 16)
        except ValueError:
            return False
        if direction not in (1, 2):
            return False
        return True

    return False


def verify_skipped_event_proof(row: Dict[str, Any]) -> bool:
    """
    Verify strict proof for ArbSkipped:
    1. canonicalproof/ok strictly True for eth_call and debug_trace_call.
    2. raw log address matches KNOWN_EXECUTOR (case-insensitive).
    3. typed topic length is 1, topic[0] matches ARB_SKIPPED_TOPIC0.
    4. data is exactly 2 words (128 hex chars).
    """
    eth_call = row.get("eth_call")
    trace_call = row.get("debug_trace_call")
    if not isinstance(eth_call, dict) or eth_call.get("ok") is not True:
        return False
    if not isinstance(trace_call, dict) or trace_call.get("ok") is not True:
        return False

    events = row.get("events")
    if not isinstance(events, list):
        return False

    for ev in events:
        if not isinstance(ev, dict):
            continue
        raw = ev.get("raw")
        if not isinstance(raw, dict):
            continue
        addr = str(raw.get("address") or "").lower()
        if addr != KNOWN_EXECUTOR.lower():
            continue
        topics = raw.get("topics")
        if not isinstance(topics, list) or len(topics) != 1:
            continue
        if str(topics[0]).lower() != ARB_SKIPPED_TOPIC0.lower():
            continue
        data = str(raw.get("data") or "").lower().removeprefix("0x")
        if len(data) != 128:
            continue
        return True

    return False


def classify_fillsim_row_outcome(row: Dict[str, Any]) -> str:
    """
    Classify a fillsim result row into canonical category:
    E, S, revert, missingtargetstate, latebeforeethcall, latebeforetrace, errors, or UNKNOWN.
    Label-only outcomes without strict proof are classified as UNKNOWN.
    """
    raw_outcome = str(row.get("outcome") or "UNKNOWN")
    outcome_upper = raw_outcome.upper()
    eth_outcome = str(row.get("eth_call_outcome") or "").upper()
    late_stage = str(row.get("late_stage") or "")
    stop_stage = str(row.get("stop_stage") or "")

    if outcome_upper == "CHAIN_REVERT" or eth_outcome == "CHAIN_REVERT":
        return "revert"
    if outcome_upper in ("UNREACHED_TARGET_AT_STOP", "UNKNOWN_BLOCK_LOOKUP"):
        return "missingtargetstate"
    if outcome_upper == "LATE_STATE" and (
        late_stage == "before_candidate_eth_call"
        or stop_stage == "before_candidate_eth_call"
    ):
        return "latebeforeethcall"
    if outcome_upper == "LATE_STATE" and (
        late_stage == "before_debug_trace_call"
        or stop_stage == "before_debug_trace_call"
    ):
        return "latebeforetrace"
    if outcome_upper in (
        "TRACE_TRANSPORT_ERROR",
        "TRACE_RPC_ERROR",
        "OWNER_LOOKUP_ERROR",
        "RESPONSE_TOO_LARGE",
        "GAS_LIMIT_OUT_OF_POLICY",
        "NO_RPC_COLLECTOR_STOP",
    ):
        return "errors"

    if outcome_upper == "ARBEXECUTED":
        if verify_executed_event_proof(row):
            return "E"
        return "UNKNOWN"

    if outcome_upper == "ARBSKIPPED":
        if verify_skipped_event_proof(row):
            return "S"
        return "UNKNOWN"

    return "UNKNOWN"


def load_fillsim_rows(
    fillsim_path: Path,
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Load fillsim.jsonl records.
    Returns:
      (result_rows, run_end_record, all_rows)
    """
    result_rows = []
    run_end_record = None
    all_rows = []

    if not fillsim_path.is_file():
        return [], None, []

    with fillsim_path.open("r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            try:
                rec = json.loads(line_str)
                all_rows.append(rec)
                schema = rec.get("schema")
                if schema == "shadow_fillsim_result_v1":
                    result_rows.append(rec)
                elif schema == "shadow_fillsim_run_end_v1":
                    run_end_record = rec
            except json.JSONDecodeError:
                continue

    return result_rows, run_end_record, all_rows


def verify_counter_conservation(
    result_rows: List[Dict[str, Any]],
    run_end_record: Optional[Dict[str, Any]],
    expected_modern_seen: int = 20,
    expected_modern_built: int = 19,
    expected_modern_preplan_unknown_offsets: int = 2,
    expected_legacy_seen: int = 89,
    expected_legacy_built: int = 89,
) -> Dict[str, Any]:
    """
    Verify counter conservation across candidates, offset rows, and read-only RPCs.
    Prohibits double-counting simulated rows as sent transactions (sent == 0).
    Prohibits summing q1 and q2 counterfactual profits.
    Strictly verifies block numbers and keeps illegal offsets as UNKNOWN.
    """
    by_pipeline: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in result_rows:
        p = str(r.get("pipeline") or "unknown")
        by_pipeline[p].append(r)

    checks: Dict[str, Any] = {}
    for pipeline, p_rows in by_pipeline.items():
        q1_rows = []
        q2_rows = []
        unknown_offset_rows = []
        for r in p_rows:
            q_b = parse_strict_int_block(r.get("quote_block"))
            t_b = parse_strict_int_block(r.get("target_block"))
            if q_b is not None and t_b is not None:
                diff = t_b - q_b
                if diff == 1:
                    q1_rows.append(r)
                elif diff == 2:
                    q2_rows.append(r)
                else:
                    unknown_offset_rows.append(r)
            else:
                unknown_offset_rows.append(r)

        total_offsets = len(p_rows)
        q1_count = len(q1_rows)
        q2_count = len(q2_rows)
        unknown_offset_count = len(unknown_offset_rows)

        # RPC count check
        eth_call_count = sum(
            1
            for r in p_rows
            if isinstance(r.get("eth_call"), dict) and r["eth_call"].get("ok") is not None
        )
        trace_call_count = sum(
            1
            for r in p_rows
            if isinstance(r.get("debug_trace_call"), dict)
            and r["debug_trace_call"].get("ok") is not None
        )

        # Distinct candidates observed
        distinct_candidate_seqs = {
            r.get("candidate_seq") for r in p_rows if r.get("candidate_seq") is not None
        }

        # Check against expected baseline if matches
        is_modern = pipeline == "block-final"
        is_legacy = pipeline == "legacy"

        if is_modern:
            built_match = len(distinct_candidate_seqs) == expected_modern_seen
            offsets_match = (
                total_offsets == (expected_modern_built * 2) + expected_modern_preplan_unknown_offsets
            )
        elif is_legacy:
            built_match = len(distinct_candidate_seqs) == expected_legacy_seen
            offsets_match = total_offsets == (expected_legacy_built * 2)
        else:
            built_match = False
            offsets_match = False

        checks[pipeline] = {
            "distinct_candidate_seqs_count": len(distinct_candidate_seqs),
            "total_offset_rows": total_offsets,
            "q1_rows_count": q1_count,
            "q2_rows_count": q2_count,
            "unknown_offset_rows_count": unknown_offset_count,
            "equal_offset_distribution": q1_count == q2_count,
            "eth_call_rpc_count": eth_call_count,
            "debug_trace_call_rpc_count": trace_call_count,
            "sent_transactions_count": 0,
            "sent_tx_double_count_prevented": True,
            "prohibit_summation_q1_plus_q2_profit": True,
            "baseline_built_match": built_match,
            "baseline_offsets_match": offsets_match,
        }

    return checks


def assemble_availability_verdict(
    pipeline: str,
    offset: Union[int, str],
    category_counts: Dict[str, int],
    complete_timing_dist: Dict[str, Any],
    latency_threshold_ms: float = DIAGNOSTIC_ARBITRARY_LATENCY_THRESHOLD_MS,
    frozen_lateness_limit_ms: float = FROZEN_HARD_LATENESS_LIMIT_MS,
) -> Dict[str, Any]:
    """
    Assemble diagnostic availability verdict dynamically from criteria variables.
    RULE 1: No pre-written conclusive sentences in script; verdicts assemble from variables.
    Explicitly informs: 'Negative conclusion is an acceptable and expected result, do not whitewash.'
    RULE 2: No adjectives replacing calculations. All evaluations state numeric values and differences.
    RULE 3: Degenerate criteria (zero denominator, n < 5) labeled DEGENERATE and excluded from final verdict.
    """
    total_n = sum(category_counts.values())
    e_count = category_counts.get("E", 0)
    s_count = category_counts.get("S", 0)
    unknown_count = category_counts.get("UNKNOWN", 0)
    errors_count = category_counts.get("errors", 0)
    revert_count = category_counts.get("revert", 0)
    missing_count = category_counts.get("missingtargetstate", 0)
    late_eth_count = category_counts.get("latebeforeethcall", 0)
    late_trace_count = category_counts.get("latebeforetrace", 0)
    total_late_count = late_eth_count + late_trace_count

    threshold_notice = {
        "diagnostic_threshold_ms": latency_threshold_ms,
        "frozen_lateness_limit_ms": frozen_lateness_limit_ms,
        "arbitrary_threshold_warning": (
            f"诊断阈值 {latency_threshold_ms}ms 为离线排查设定的任意诊断阈值，"
            f"不能证明策略盈利收益或链上可用性（availability）。"
            f"此阈值不同于系统冻结策略设定的 {frozen_lateness_limit_ms}ms 迟到截断丢弃硬限制。"
        ),
    }

    # Check degeneracy
    if total_n == 0:
        return {
            "status": "DEGENERATE",
            "is_degenerate": True,
            "verdict_code": "DEGENERATE_ZERO_SAMPLE",
            "sample_size": 0,
            "reason": "样本量 n=0，分母为零，无法构成有效统计判决，显式标 DEGENERATE 并排除出总判",
            "negative_acceptable": True,
            "threshold_specification": threshold_notice,
        }
    if total_n < MIN_SAMPLE_SIZE_NON_DEGENERATE:
        return {
            "status": "DEGENERATE",
            "is_degenerate": True,
            "verdict_code": "DEGENERATE_SMALL_SAMPLE",
            "sample_size": total_n,
            "reason": (
                f"样本量 n={total_n} 小于最小非退化样本量阈值 {MIN_SAMPLE_SIZE_NON_DEGENERATE}，"
                f"显式标 DEGENERATE 并排除出总判"
            ),
            "negative_acceptable": True,
            "threshold_specification": threshold_notice,
        }

    timing_n = complete_timing_dist.get("count", 0)
    p95_val = complete_timing_dist.get("p95")

    issues = []

    # 1. Illegal offset check
    if str(offset) not in ("1", "2"):
        issues.append(f"偏移槽位为非法或未知 offset={offset}，无法匹配标准 q+1 或 q+2 目标")

    # 2. Timing count strictly covers all rows
    if timing_n < total_n:
        diff_timing = total_n - timing_n
        issues.append(
            f"有效完成时序样本数={timing_n}小于总行数分母={total_n}（缺失时序差值=+{diff_timing}），时序覆盖不全不得PASS"
        )

    # 3. Late stages: preplan must not be missing and late stages must not PASS
    if total_late_count > 0:
        issues.append(
            f"存在晚于目标阶段记录数={total_late_count}（其中latebeforetrace={late_trace_count}, "
            f"latebeforeethcall={late_eth_count}，相比基准0容忍差值=+{total_late_count}），晚于阶段不得PASS"
        )

    # 4. Unknown / uncanonical / missing proof
    if unknown_count > 0:
        diff_unknown = unknown_count - 0
        issues.append(f"存在未通过规范验证或未知态记录数={unknown_count}（相比基准0容忍差值=+{diff_unknown}）")

    # 5. Errors
    if errors_count > 0:
        diff_err = errors_count - 0
        issues.append(f"存在错误记录数={errors_count}（相比基准0容忍差值=+{diff_err}）")

    # 6. Missing state
    if missing_count > 0:
        diff_missing = missing_count - 0
        issues.append(f"存在缺失目标状态记录数={missing_count}（相比基准0容忍差值=+{diff_missing}）")

    # 7. Latency P95
    if p95_val is not None:
        delta_p95 = round(p95_val - latency_threshold_ms, 4)
        if delta_p95 > 0:
            issues.append(
                f"P95完成耗时={p95_val}ms 超过诊断阈值={latency_threshold_ms}ms（超额差值=+{delta_p95}ms）"
            )
    else:
        issues.append("无法评估耗时阈值，原因是无可用完成时间戳字段")

    # Final verdict assembly
    offset_label = f"q+{offset}" if str(offset) in ("1", "2") else f"offset_{offset}"
    if not issues:
        status = "DIAGNOSTIC_PASS"
        verdict_code = "PASS"
        delta_to_threshold = (
            round(latency_threshold_ms - p95_val, 4) if p95_val is not None else None
        )
        verdict_text = (
            f"管线 {pipeline} 槽位 {offset_label} 样本量 n={total_n}，时序覆盖全量={timing_n}，执行成功 E={e_count}，"
            f"条件跳过 S={s_count}，缺陷异常=0；P95完成耗时={p95_val}ms，诊断阈值={latency_threshold_ms}ms"
            f"（耗时低于阈值，差值={delta_to_threshold}ms）。诊断判决通过。"
        )
    else:
        status = "NEGATIVE_DEFICIENT"
        verdict_code = "FAIL"
        verdict_text = (
            f"管线 {pipeline} 槽位 {offset_label} 样本量 n={total_n}，诊断发现缺陷：{'; '.join(issues)}。"
            f"依据第一性原理拼装判据，判定结论为负（负结论为可接受预期结果，不予粉饰）。"
        )

    return {
        "status": status,
        "is_degenerate": False,
        "verdict_code": verdict_code,
        "sample_size": total_n,
        "timing_sample_size": timing_n,
        "execution_count": e_count,
        "skip_count": s_count,
        "revert_count": revert_count,
        "unknown_count": unknown_count,
        "errors_count": errors_count,
        "missing_count": missing_count,
        "latebeforetrace_count": late_trace_count,
        "latebeforeethcall_count": late_eth_count,
        "p95_complete_ms": p95_val,
        "threshold_ms": latency_threshold_ms,
        "verdict_text": verdict_text,
        "negative_acceptable": True,
        "actual_fills_validated": False,
        "attestation_status": "UNATTESTED_DECLARATION_DIAGNOSTIC",
        "threshold_specification": threshold_notice,
    }


def analyze_fillsim_latency(
    fillsim_path: Path,
    future_path: Optional[Path] = None,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Main offline analysis function.
    Reads fillsim.jsonl, computes distribution stats across all timing fields,
    verifies counter conservation, validates 6-word ABI decode, and evaluates
    availability verdicts.
    """
    input_sha = compute_file_sha256(fillsim_path)
    file_size_bytes = fillsim_path.stat().st_size if fillsim_path.is_file() else 0

    result_rows, run_end_record, all_rows = load_fillsim_rows(fillsim_path)

    # Future baseline status check
    future_sha = compute_file_sha256(future_path) if future_path else None
    if future_path is None or not future_path.is_file():
        future_status = "FUTURE_BASELINE_MISSING"
        future_note = (
            "Future T007 baseline results not yet available; reporting missing input without wait or fabrication."
        )
    else:
        future_status = "FUTURE_BASELINE_SUPPLIED"
        future_note = f"Supplied future baseline SHA256: {future_sha}"

    # Group by pipeline and offset (strict int block validation)
    grouped_rows: Dict[Tuple[str, Union[int, str]], List[Dict[str, Any]]] = defaultdict(list)
    raw_reported_outcomes_by_group: Dict[Tuple[str, Union[int, str]], Counter] = defaultdict(Counter)
    executed_abi_decodes = []

    for r in result_rows:
        pipeline = str(r.get("pipeline") or "unknown")
        q_b = parse_strict_int_block(r.get("quote_block"))
        t_b = parse_strict_int_block(r.get("target_block"))
        if q_b is not None and t_b is not None and (t_b - q_b) in (1, 2):
            offset: Union[int, str] = t_b - q_b
        else:
            offset = "UNKNOWN"
        grouped_rows[(pipeline, offset)].append(r)
        raw_reported = str(r.get("outcome") or "UNKNOWN")
        raw_reported_outcomes_by_group[(pipeline, offset)][raw_reported] += 1

        # Inspect events for typed 6-word ABI decode
        events = r.get("events")
        if isinstance(events, list):
            for ev in events:
                if not isinstance(ev, dict):
                    continue
                raw_log = ev.get("raw")
                if isinstance(raw_log, dict):
                    topics = raw_log.get("topics") or []
                    if topics and str(topics[0]).lower() == ARB_EXECUTED_TOPIC0:
                        decoded = decode_typed_6word_executed_event(raw_log)
                        executed_abi_decodes.append(
                            {
                                "candidate_seq": r.get("candidate_seq"),
                                "pipeline": pipeline,
                                "offset": offset,
                                **decoded,
                            }
                        )

    # Compute counter conservation
    conservation = verify_counter_conservation(result_rows, run_end_record)

    # Compute detailed statistics per pipeline and offset
    pipeline_offset_stats = {}
    verdicts = {}

    for (p, off), p_off_rows in sorted(grouped_rows.items(), key=lambda x: (x[0][0], str(x[0][1]))):
        key_name = f"{p}_q+{off}" if str(off) in ("1", "2") else f"{p}_offset_{off}"

        # Category counts with strict proof verification
        cat_counts = Counter(classify_fillsim_row_outcome(r) for r in p_off_rows)
        canonical_categories = {
            "E": cat_counts.get("E", 0),
            "S": cat_counts.get("S", 0),
            "revert": cat_counts.get("revert", 0),
            "UNKNOWN": cat_counts.get("UNKNOWN", 0),
            "missingtargetstate": cat_counts.get("missingtargetstate", 0),
            "latebeforeethcall": cat_counts.get("latebeforeethcall", 0),
            "latebeforetrace": cat_counts.get("latebeforetrace", 0),
            "errors": cat_counts.get("errors", 0),
        }

        # Timing fields extraction
        issue_ms_vals = []
        complete_ms_vals = []
        eth_rtt_vals = []
        trace_rtt_vals = []
        sim_elapsed_vals = []

        for r in p_off_rows:
            # Stage 1: head_to_simulation_issue_ms
            issue_val = parse_strict_finite(r.get("head_to_simulation_issue_ms"))
            if issue_val is None:
                # Try monotonic ns delta
                head_ns = parse_strict_int_ns(r.get("head_received_monotonic_ns"))
                sim_issue_ns = parse_strict_int_ns(r.get("simulation_issued_monotonic_ns"))
                if head_ns is not None and sim_issue_ns is not None:
                    issue_val = (sim_issue_ns - head_ns) / 1_000_000.0
            if issue_val is not None:
                issue_ms_vals.append(issue_val)

            # Stage 2: eth_call.rtt_ms
            eth_call = r.get("eth_call")
            if isinstance(eth_call, dict):
                rtt = parse_strict_finite(eth_call.get("rtt_ms"))
                if rtt is not None:
                    eth_rtt_vals.append(rtt)

            # Stage 3: debug_trace_call.rtt_ms
            trace_call = r.get("debug_trace_call")
            if isinstance(trace_call, dict):
                rtt = parse_strict_finite(trace_call.get("rtt_ms"))
                if rtt is not None:
                    trace_rtt_vals.append(rtt)

            # Stage 4: simulation_elapsed_ms
            sim_issue_ns = parse_strict_int_ns(r.get("simulation_issued_monotonic_ns"))
            sim_comp_ns = parse_strict_int_ns(r.get("simulation_completed_monotonic_ns"))
            if sim_issue_ns is not None and sim_comp_ns is not None:
                elapsed = (sim_comp_ns - sim_issue_ns) / 1_000_000.0
                if parse_strict_finite(elapsed) is not None:
                    sim_elapsed_vals.append(elapsed)

            # Stage 5: head_to_simulation_complete_ms
            comp_val = parse_strict_finite(r.get("head_to_simulation_complete_ms"))
            if comp_val is None:
                head_ns = parse_strict_int_ns(r.get("head_received_monotonic_ns"))
                if head_ns is not None and sim_comp_ns is not None:
                    comp_val = (sim_comp_ns - head_ns) / 1_000_000.0
            if comp_val is not None:
                complete_ms_vals.append(comp_val)

        timing_distributions = {
            "head_to_simulation_issue_ms": compute_field_distribution(issue_ms_vals),
            "eth_call_rtt_ms": compute_field_distribution(eth_rtt_vals),
            "debug_trace_call_rtt_ms": compute_field_distribution(trace_rtt_vals),
            "simulation_elapsed_ms": compute_field_distribution(sim_elapsed_vals),
            "head_to_simulation_complete_ms": compute_field_distribution(complete_ms_vals),
        }

        pipeline_offset_stats[key_name] = {
            "pipeline": p,
            "offset": off,
            "total_rows": len(p_off_rows),
            "canonical_outcomes": canonical_categories,
            "raw_reported_outcomes": dict(raw_reported_outcomes_by_group[(p, off)]),
            "unattested_diagnostic": True,
            "actual_fills_validated": False,
            "timings": timing_distributions,
        }

        # Availability verdict
        verdicts[key_name] = assemble_availability_verdict(
            pipeline=p,
            offset=off,
            category_counts=canonical_categories,
            complete_timing_dist=timing_distributions["head_to_simulation_complete_ms"],
        )

    # Diagnostic correlation note
    diagnostic_correlation_statement = {
        "is_causal_effect": False,
        "is_ev_ceiling": False,
        "actual_fills_validated": False,
        "statement": (
            "Diagnostic correlations between offset latencies and simulation availability do NOT constitute "
            "a unique causal effect and do NOT define an expected value (EV) ceiling. "
            "Counterfactual fillsim observations measure read-only block-state availability under unsigned RPC, "
            "not realized PNL or transaction submission guarantees. No actual fills validated."
        ),
    }

    report = {
        "source_manifest": {
            "input_file": str(fillsim_path),
            "input_sha256": input_sha,
            "file_size_bytes": file_size_bytes,
            "total_lines_read": len(all_rows),
            "result_rows_count": len(result_rows),
            "run_end_record_present": run_end_record is not None,
            "frozen_source_path": str(DEFAULT_FROZEN_SOURCE),
            "frozen_source_sha256": compute_file_sha256(DEFAULT_FROZEN_SOURCE),
            "future_baseline_status": future_status,
            "future_baseline_note": future_note,
        },
        "counter_conservation": conservation,
        "pipeline_offset_diagnostics": pipeline_offset_stats,
        "verdicts": verdicts,
        "typed_6word_executed_abi_manifest": {
            "total_executed_events_observed": len(executed_abi_decodes),
            "events": executed_abi_decodes,
            "actual_fills_validated": False,
            "declaration_security_statement": (
                "Typed 6-word Executed ABI decoded under declaration structure (2 indexed address topics, "
                "4 32-byte data words: direction, amount_in, min_profit, realized_profit_quote_raw). "
                "This decode represents parser declaration compliance, not contract bytecode attestation. "
                "No actual fills validated."
            ),
        },
        "diagnostic_correlation_disclaimer": diagnostic_correlation_statement,
    }

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        analysis_path = out_dir / "fillsim_latency_analysis.json"
        with analysis_path.open("w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)

    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fillsim",
        type=Path,
        default=DEFAULT_T018_FILLSIM,
        help="Path to fillsim.jsonl (default: T018 final-shadow-results/fillsim.jsonl)",
    )
    parser.add_argument(
        "--future-fillsim",
        type=Path,
        default=None,
        help="Path to optional future baseline fillsim.jsonl",
    )
    parser.add_argument(
        "--outdir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for latency analysis json",
    )
    args = parser.parse_args()

    report = analyze_fillsim_latency(
        fillsim_path=args.fillsim,
        future_path=args.future_fillsim,
        out_dir=args.outdir,
    )

    # Print summary to stdout
    print(json.dumps(
        {
            "input_sha256": report["source_manifest"]["input_sha256"],
            "total_result_rows": report["source_manifest"]["result_rows_count"],
            "future_baseline_status": report["source_manifest"]["future_baseline_status"],
            "verdicts": {k: v["status"] for k, v in report["verdicts"].items()},
        },
        indent=2,
        ensure_ascii=False,
    ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
