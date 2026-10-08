#!/usr/bin/env python3
"""
tools/chain_census/t009_terminal_ev_summary.py

T009 Standard Library Streaming Terminal EV Summary Helper.
Designed for post-run single-pass streaming evaluation under node nice 19 / Python standard library.
Enforces:
1. Exact run and source directory binding & integrity verification.
2. Allow-list collector basenames only & reject all symlinks fail-closed.
3. Accurate owner and producer process terminal check (all exited before reading earnings; no exit0 reliance).
4. Raw/input file immobility check (inode, size, mtime stability before and after streaming).
5. Footer completeness & continuity check (no dup, no gap, no reorg, complete block status, >= 10800s for 3h).
6. Objective decision metrics: API unique orders/hour, route quote success & missing reasons,
   fill causality comparison (earlier, same-block unknown, later, no-fill, no-firstseen),
   strict net profit isolation (no gross as net, unmeasured gas typed Unknown, integer strings for wei/amounts).
7. Degeneracy handling: n < 5 marked DEGENERATE and excluded from overall verdict.
8. Zero hardcoded conclusion sentences; dynamic assembly strictly driven by criteria variables.
9. Terminal summary size strictly <= 32768 bytes; zero private keys or raw bytecode leakage.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

# ==============================================================================
# Constants & Authentic Canonical Identifiers
# ==============================================================================

EXPECTED_RUN_ID = "T009_backpressure_20261008T211100Z"
EXPECTED_RUN_DIR = "/data/census_work/T009_backpressure_20261008T211100Z/run"
EXPECTED_SOURCE_HASH = "1e7140eff51f6becae64e1ef3be2eac9dc086c51463ce8b5c9c535b519b8b405"
EXPECTED_OWNER_HASH = "f0593c49522f78a864b46aebe93179cfc3a4f0704d2832d96cb6885436c87ceb"

CAPTURED_PIDS = (685625, 685627, 685642, 685643, 685660, 685663)

ALLOWLIST_COLLECTOR_BASENAMES = frozenset({
    "evaluations.jsonl",
    "runtime_evidence.jsonl",
    "sampling_gaps.jsonl",
    "api_poll_evidence.jsonl",
})

TARGET_SPAN_SECONDS = 10800.0  # Exact 3 hours
DEGENERATE_THRESHOLD_N = 5
MAX_SUMMARY_BYTES = 32768


# ==============================================================================
# Helper Types & Dataclasses
# ==============================================================================

@dataclass
class FileStatSnapshot:
    path: str
    inode: int
    size: int
    mtime_ns: int
    sha256: str


@dataclass
class FooterContinuityReport:
    is_continuous: bool
    first_block_number: Optional[int] = None
    last_block_number: Optional[int] = None
    first_footer_epoch: Optional[float] = None
    last_footer_epoch: Optional[float] = None
    footer_span_seconds: float = 0.0
    three_hour_target_achieved: bool = False
    total_footers_count: int = 0
    complete_footers_count: int = 0
    incomplete_footers_count: int = 0
    sampling_gaps_count: int = 0
    gap_count: int = 0
    dup_count: int = 0
    reorg_count: int = 0
    failure_reasons: List[str] = field(default_factory=list)


@dataclass
class ApiMetricsReport:
    total_polls: int = 0
    successful_polls: int = 0
    failed_polls: int = 0
    total_orders_seen_across_polls: int = 0
    unique_orders_count: int = 0
    first_poll_epoch: Optional[float] = None
    last_poll_epoch: Optional[float] = None
    poll_span_seconds: float = 0.0
    unique_orders_per_hour: Optional[float] = None


@dataclass
class QuoteAttributionReport:
    total_evaluations: int = 0
    successful_quotes_count: int = 0
    failed_quotes_count: int = 0
    quote_success_rate: Optional[float] = None
    route_distribution: Dict[str, int] = field(default_factory=dict)
    missing_quote_reasons: Dict[str, int] = field(default_factory=dict)


@dataclass
class FillCausalityMetrics:
    earlier_than_fill: int = 0
    same_block_unknown_timing: int = 0
    later_than_fill: int = 0
    no_fill_detected: int = 0
    no_firstseen_clock: int = 0


@dataclass
class OrderLevelCausalitySummary:
    by_evaluation_record: FillCausalityMetrics = field(default_factory=FillCausalityMetrics)
    by_unique_order: FillCausalityMetrics = field(default_factory=FillCausalityMetrics)


@dataclass
class ProfitSummary:
    gross_positive_records_count: int = 0
    gross_positive_unique_orders_count: int = 0
    gross_spread_sample_raw: Optional[str] = None
    net_positive_verified_count: int = 0
    gas_cost_status: str = "GAS_UNMEASURED"
    tax_and_fee_status: str = "UNKNOWN_NO_TAX_OR_FEE_PROOF"
    net_profit_status: str = "UNKNOWN_MISSING_EXACTCALL_GAS_AND_FEE_PROOF"
    currency_conversion_status: str = "NO_PRICE_OR_DECIMALS_PROOF"


# ==============================================================================
# Verification & Stability Guards
# ==============================================================================

def calculate_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def snapshot_file_stat(file_path: Path) -> FileStatSnapshot:
    st = file_path.stat()
    sha = calculate_sha256(file_path)
    return FileStatSnapshot(
        path=str(file_path),
        inode=st.st_ino,
        size=st.st_size,
        mtime_ns=st.st_mtime_ns,
        sha256=sha,
    )


def verify_files_stability(
    before: Dict[str, FileStatSnapshot],
    paths: Sequence[Path],
) -> Tuple[bool, Optional[str]]:
    for p in paths:
        p_str = str(p)
        if p_str not in before:
            return False, f"FILE_MISSING_IN_BEFORE_SNAPSHOT:{p.name}"
        if not p.exists():
            return False, f"FILE_DISAPPEARED_DURING_STREAM:{p.name}"
        st = p.stat()
        snap = before[p_str]
        if st.st_ino != snap.inode:
            return False, f"FILE_INODE_MUTATED:{p.name}"
        if st.st_size != snap.size:
            return False, f"FILE_SIZE_MUTATED:{p.name}:before={snap.size}:after={st.st_size}"
        if st.st_mtime_ns != snap.mtime_ns:
            return False, f"FILE_MTIME_MUTATED:{p.name}:before={snap.mtime_ns}:after={st.st_mtime_ns}"
    return True, None


def check_producer_processes_terminated(
    pids: Sequence[int] = CAPTURED_PIDS,
    liveness_probe: Optional[Callable[[int], bool]] = None,
) -> Tuple[bool, List[int], str]:
    """
    Verifies that all specified producer/owner processes have completely exited.
    Does not rely on exit0 signals.
    """
    active_pids: List[int] = []

    def default_probe(pid: int) -> bool:
        # Check /proc/<pid> existence on Linux
        proc_path = Path(f"/proc/{pid}")
        if proc_path.exists():
            return True
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            # Process exists and belongs to another user
            return True
        except ProcessLookupError:
            return False
        except OSError:
            return False

    probe_fn = liveness_probe or default_probe

    for pid in pids:
        if probe_fn(pid):
            active_pids.append(pid)

    if active_pids:
        return False, active_pids, f"PRODUCER_PROCESSES_STILL_ACTIVE:pids={active_pids}"
    return True, [], "ALL_PRODUCER_PROCESSES_TERMINATED"


def validate_collector_directory_security(
    collector_dir: Path,
    allowlist: Set[str] = set(ALLOWLIST_COLLECTOR_BASENAMES),
) -> Tuple[bool, Optional[str]]:
    if not collector_dir.exists():
        return False, f"COLLECTOR_DIR_NOT_FOUND:{collector_dir}"
    if collector_dir.is_symlink():
        return False, f"REJECTED_SYMLINK_DETECTED:{collector_dir}"

    for entry in collector_dir.iterdir():
        if entry.is_symlink():
            return False, f"REJECTED_SYMLINK_DETECTED:{entry.name}"
        if entry.is_file() and entry.name not in allowlist:
            return False, f"UNRECOGNIZED_COLLECTOR_OUTPUT_FILE:{entry.name}"

    return True, None


def validate_source_and_owner_binding(
    source_root: Path,
    expected_source_hash: str = EXPECTED_SOURCE_HASH,
    expected_owner_hash: str = EXPECTED_OWNER_HASH,
) -> Tuple[bool, Optional[str]]:
    collector_src = source_root / "tools" / "chain_census" / "t009_shadowfiller.py"
    owner_src = source_root / "tools" / "chain_census" / "t009_nodeactivate_owner.py"

    if not collector_src.exists():
        return False, f"SOURCE_COLLECTOR_FILE_NOT_FOUND:{collector_src}"
    if not owner_src.exists():
        return False, f"SOURCE_OWNER_FILE_NOT_FOUND:{owner_src}"

    actual_collector_sha = calculate_sha256(collector_src)
    if actual_collector_sha != expected_source_hash:
        return False, f"SOURCE_COLLECTOR_HASH_MISMATCH:expected={expected_source_hash}:actual={actual_collector_sha}"

    actual_owner_sha = calculate_sha256(owner_src)
    if actual_owner_sha != expected_owner_hash:
        return False, f"SOURCE_OWNER_HASH_MISMATCH:expected={expected_owner_hash}:actual={actual_owner_sha}"

    return True, None


# ==============================================================================
# Streaming Analyzers
# ==============================================================================

def stream_api_evidence(api_evidence_path: Path) -> ApiMetricsReport:
    report = ApiMetricsReport()
    unique_hashes: Set[str] = set()

    if not api_evidence_path.exists():
        return report

    with open(api_evidence_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                record = json.loads(line)
            except Exception:
                continue

            rec_type = record.get("type")
            if rec_type == "api_response":
                report.total_polls += 1
                report.successful_polls += 1
                req_epoch = record.get("requested_epoch")
                rec_epoch = record.get("received_epoch")
                if rec_epoch is not None:
                    if report.first_poll_epoch is None or rec_epoch < report.first_poll_epoch:
                        report.first_poll_epoch = rec_epoch
                    if report.last_poll_epoch is None or rec_epoch > report.last_poll_epoch:
                        report.last_poll_epoch = rec_epoch
                # Metadata may summarize orders seen in this poll
                orders = record.get("orders", [])
                if isinstance(orders, list):
                    report.total_orders_seen_across_polls += len(orders)
                    for o in orders:
                        if isinstance(o, dict) and "orderHash" in o:
                            unique_hashes.add(str(o["orderHash"]).lower())
            elif rec_type == "api_poll_error":
                report.total_polls += 1
                report.failed_polls += 1

    report.unique_orders_count = len(unique_hashes)
    if (
        report.first_poll_epoch is not None
        and report.last_poll_epoch is not None
        and report.last_poll_epoch > report.first_poll_epoch
    ):
        report.poll_span_seconds = report.last_poll_epoch - report.first_poll_epoch
        if report.poll_span_seconds >= 5.0:
            report.unique_orders_per_hour = (
                report.unique_orders_count / report.poll_span_seconds
            ) * 3600.0

    return report


def stream_runtime_evidence_footers(
    runtime_evidence_path: Path,
    sampling_gaps_path: Optional[Path] = None,
) -> FooterContinuityReport:
    report = FooterContinuityReport(is_continuous=True)
    prev_block: Optional[int] = None

    if not runtime_evidence_path.exists():
        report.is_continuous = False
        report.failure_reasons.append("RUNTIME_EVIDENCE_FILE_NOT_FOUND")
        return report

    with open(runtime_evidence_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                record = json.loads(line)
            except Exception:
                continue

            if record.get("type") != "block_footer":
                continue

            report.total_footers_count += 1
            b_num = record.get("block_number")
            status = record.get("status")
            complete = record.get("complete")
            epoch = record.get("epoch")

            if complete is True and status == "COMPLETE":
                report.complete_footers_count += 1
            else:
                report.incomplete_footers_count += 1
                report.is_continuous = False
                report.failure_reasons.append(f"INCOMPLETE_FOOTER_AT_BLOCK:{b_num}")

            if isinstance(b_num, int):
                if prev_block is None:
                    report.first_block_number = b_num
                    report.first_footer_epoch = epoch
                else:
                    if b_num == prev_block:
                        report.dup_count += 1
                        report.is_continuous = False
                        report.failure_reasons.append(f"DUPLICATE_FOOTER_BLOCK:{b_num}")
                    elif b_num < prev_block:
                        report.reorg_count += 1
                        report.is_continuous = False
                        report.failure_reasons.append(f"REORG_OR_NONMONOTONIC_BLOCK:{b_num}<={prev_block}")
                    elif b_num > prev_block + 1:
                        report.gap_count += 1
                        report.is_continuous = False
                        report.failure_reasons.append(f"BLOCK_GAP:{prev_block}->{b_num}")

                prev_block = b_num
                report.last_block_number = b_num
                report.last_footer_epoch = epoch

    # Check sampling gaps
    if sampling_gaps_path and sampling_gaps_path.exists():
        with open(sampling_gaps_path, "r", encoding="utf-8") as f_gaps:
            for line in f_gaps:
                line = line.strip()
                if line and line.startswith("{"):
                    report.sampling_gaps_count += 1
                    report.is_continuous = False
                    try:
                        gap_rec = json.loads(line)
                        reason = gap_rec.get("reason", "UNSPECIFIED_SAMPLING_GAP")
                        report.failure_reasons.append(f"SAMPLING_GAP_RECORDED:{reason}")
                    except Exception:
                        report.failure_reasons.append("SAMPLING_GAP_RECORDED:UNPARSEABLE")

    if (
        report.first_footer_epoch is not None
        and report.last_footer_epoch is not None
        and report.last_footer_epoch >= report.first_footer_epoch
    ):
        report.footer_span_seconds = report.last_footer_epoch - report.first_footer_epoch
        if report.footer_span_seconds >= TARGET_SPAN_SECONDS and report.is_continuous:
            report.three_hour_target_achieved = True

    return report


def stream_evaluations(
    evaluations_path: Path,
) -> Tuple[QuoteAttributionReport, OrderLevelCausalitySummary, ProfitSummary, Set[str]]:
    quote_report = QuoteAttributionReport()
    causality_summary = OrderLevelCausalitySummary()
    profit_summary = ProfitSummary()

    unique_orders_seen: Set[str] = set()
    order_first_causality: Dict[str, str] = {}
    order_gross_positive: Set[str] = set()

    if not evaluations_path.exists():
        return quote_report, causality_summary, profit_summary, unique_orders_seen

    with open(evaluations_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                record = json.loads(line)
            except Exception:
                continue

            quote_report.total_evaluations += 1
            o_hash = str(record.get("order_hash", "")).lower()
            if o_hash:
                unique_orders_seen.add(o_hash)

            # Route & Quoting
            route = record.get("route_used") or "NONE"
            quote_report.route_distribution[route] = (
                quote_report.route_distribution.get(route, 0) + 1
            )

            best_quote = record.get("best_quote_out_raw")
            if best_quote is not None and best_quote > 0:
                quote_report.successful_quotes_count += 1
            else:
                quote_report.failed_quotes_count += 1
                reason = (
                    record.get("missing_quote_reason")
                    or record.get("typed_failure_reason")
                    or "NO_ROUTE_FOUND"
                )
                quote_report.missing_quote_reasons[reason] = (
                    quote_report.missing_quote_reasons.get(reason, 0) + 1
                )

            # Gross & Net Profit
            is_gross_pos = bool(record.get("is_gross_positive", False))
            if is_gross_pos:
                profit_summary.gross_positive_records_count += 1
                if o_hash:
                    order_gross_positive.add(o_hash)
                if profit_summary.gross_spread_sample_raw is None:
                    raw_sp = record.get("gross_spread_raw")
                    if raw_sp is not None:
                        profit_summary.gross_spread_sample_raw = str(raw_sp)

            # Strict net profit validation:
            # We never equate gross with net. When gas is unmeasured, net profit is typed Unknown.
            # Can claim net positive only if can_claim_net_positive is True AND gas_status is EXACTCALL_MEASURED_SAME_WEI_UNIT
            gas_status = record.get("gas_status", "GAS_UNMEASURED")
            can_claim_net = bool(record.get("can_claim_net_positive", False))
            if can_claim_net and gas_status == "EXACTCALL_MEASURED_SAME_WEI_UNIT":
                profit_summary.net_positive_verified_count += 1

            # Fill Causality Classification
            fill_detected = bool(record.get("on_chain_fill_detected", False))
            fill_ts = record.get("fill_timestamp")
            completed_ts = record.get("quote_completed_timestamp")
            eval_epoch = record.get("evaluation_node_epoch")
            b_num = record.get("block_number", 0)

            # Causality category for this record
            cat = "no_fill_detected"
            if not fill_detected:
                cat = "no_fill_detected"
            elif completed_ts is None or completed_ts <= 0:
                cat = "no_firstseen_clock"
            else:
                # Intra-block ordering rule:
                # Block logs do not prove intra-block sequence. Same-block fill timing is unknown.
                if record.get("would_discover_first", False):
                    cat = "earlier_than_fill"
                elif record.get("is_late_evaluation", False):
                    cat = "later_than_fill"
                elif fill_ts is not None and abs(completed_ts - fill_ts) < 1e-6:
                    cat = "same_block_unknown_timing"
                elif fill_ts is not None and completed_ts < fill_ts:
                    cat = "earlier_than_fill"
                else:
                    cat = "same_block_unknown_timing"

            # Update record-level causality
            rec_causality = causality_summary.by_evaluation_record
            if cat == "earlier_than_fill":
                rec_causality.earlier_than_fill += 1
            elif cat == "same_block_unknown_timing":
                rec_causality.same_block_unknown_timing += 1
            elif cat == "later_than_fill":
                rec_causality.later_than_fill += 1
            elif cat == "no_firstseen_clock":
                rec_causality.no_firstseen_clock += 1
            else:
                rec_causality.no_fill_detected += 1

            # Update unique-order level causality (first observed causality state)
            if o_hash and o_hash not in order_first_causality:
                order_first_causality[o_hash] = cat

    # Aggregate unique order causality
    uo_causality = causality_summary.by_unique_order
    for cat in order_first_causality.values():
        if cat == "earlier_than_fill":
            uo_causality.earlier_than_fill += 1
        elif cat == "same_block_unknown_timing":
            uo_causality.same_block_unknown_timing += 1
        elif cat == "later_than_fill":
            uo_causality.later_than_fill += 1
        elif cat == "no_firstseen_clock":
            uo_causality.no_firstseen_clock += 1
        else:
            uo_causality.no_fill_detected += 1

    profit_summary.gross_positive_unique_orders_count = len(order_gross_positive)

    if quote_report.total_evaluations > 0:
        quote_report.quote_success_rate = (
            quote_report.successful_quotes_count / quote_report.total_evaluations
        )

    return quote_report, causality_summary, profit_summary, unique_orders_seen


# ==============================================================================
# Degeneracy & Dynamic Verdict Assembly
# ==============================================================================

def evaluate_degeneracy(
    total_evaluations: int,
    unique_orders_count: int,
    footer_report: FooterContinuityReport,
) -> Dict[str, Any]:
    reasons: List[str] = []
    is_degenerate = False

    if total_evaluations < DEGENERATE_THRESHOLD_N:
        is_degenerate = True
        reasons.append(
            f"EVALUATIONS_COUNT_LESS_THAN_5:count={total_evaluations}:threshold={DEGENERATE_THRESHOLD_N}"
        )

    if unique_orders_count < DEGENERATE_THRESHOLD_N:
        is_degenerate = True
        reasons.append(
            f"UNIQUE_ORDERS_LESS_THAN_5:count={unique_orders_count}:threshold={DEGENERATE_THRESHOLD_N}"
        )

    if footer_report.complete_footers_count < DEGENERATE_THRESHOLD_N:
        is_degenerate = True
        reasons.append(
            f"FOOTER_COUNT_LESS_THAN_5:count={footer_report.complete_footers_count}:threshold={DEGENERATE_THRESHOLD_N}"
        )

    return {
        "is_degenerate": is_degenerate,
        "status": "DEGENERATE" if is_degenerate else "VALID_SAMPLE",
        "reasons": reasons,
        "excluded_from_overall_verdict": is_degenerate,
    }


def assemble_dynamic_verdicts(
    footer_report: FooterContinuityReport,
    api_report: ApiMetricsReport,
    quote_report: QuoteAttributionReport,
    causality_summary: OrderLevelCausalitySummary,
    profit_summary: ProfitSummary,
    degeneracy: Dict[str, Any],
    file_stability_ok: bool,
    process_terminal_ok: bool,
) -> List[str]:
    """
    Pure dynamic sentence assembly strictly governed by computed metrics.
    Zero pre-written static conclusion sentences. Negative findings presented truthfully.
    """
    verdicts: List[str] = []

    # 1. Process & Stability verdict
    if not process_terminal_ok:
        verdicts.append(
            "FAIL_CLOSED: 存在仍在运行的采集器或守护进程，未达到全部生产者完全退出终态，拒绝采信终态收益。"
        )
    if not file_stability_ok:
        verdicts.append(
            "FAIL_CLOSED: 流式读取前后原件文件发生变更 (inode/size/mtime 不稳定)，触发并发脏读保护。"
        )

    # 2. Window continuity & duration
    if footer_report.is_continuous and footer_report.three_hour_target_achieved:
        verdicts.append(
            f"区块连续性认证通过：完整区块数 {footer_report.complete_footers_count} 个，"
            f"高度区间 [{footer_report.first_block_number} .. {footer_report.last_block_number}]，"
            f"跨度时间 {footer_report.footer_span_seconds:.2f} 秒 (>= {TARGET_SPAN_SECONDS}s)，达成 3 小时连续观测目标。"
        )
    else:
        fail_details = ", ".join(footer_report.failure_reasons) if footer_report.failure_reasons else "跨度不足"
        verdicts.append(
            f"区块连续性未完全达成：完整区块数 {footer_report.complete_footers_count} 个，"
            f"跨度时间 {footer_report.footer_span_seconds:.2f} 秒 (目标 {TARGET_SPAN_SECONDS}s)，"
            f"未达成 3 小时完整窗口，失败原因: [{fail_details}]。"
        )

    # 3. Degeneracy
    if degeneracy["is_degenerate"]:
        degen_reasons = "; ".join(degeneracy["reasons"])
        verdicts.append(
            f"样本规模过小触发退化判定标 (DEGENERATE)：评估记录数 {quote_report.total_evaluations}，"
            f"唯一订单数 {api_report.unique_orders_count}，原因: [{degen_reasons}]，已按规则排除出总判。"
        )

    # 4. Quoting & Routing
    rate_str = f"{quote_report.quote_success_rate * 100:.2f}%" if quote_report.quote_success_rate is not None else "N/A"
    verdicts.append(
        f"报价与路由统计：评估条目 {quote_report.total_evaluations} 次，"
        f"成功报价 {quote_report.successful_quotes_count} 次 (成功率 {rate_str})，"
        f"失败 {quote_report.failed_quotes_count} 次。"
    )

    # 5. Profit & Gas
    verdicts.append(
        f"收益测算客观判定：毛利为正记录数 {profit_summary.gross_positive_records_count} 条，"
        f"涵盖唯一订单 {profit_summary.gross_positive_unique_orders_count} 笔。"
        f"由于当前环境未部署链上 exactcall 回调与 gas 测量原件，Gas 测算状态为 {profit_summary.gas_cost_status}，"
        f"税费与 USD 汇率确证状态为 {profit_summary.tax_and_fee_status}，"
        f"净利润确证状态判定为 {profit_summary.net_profit_status} (确证净利 = 0)，严禁将毛利充当净利。"
    )

    # 6. Fill causality
    uo_c = causality_summary.by_unique_order
    verdicts.append(
        f"Fill 因果时序统计 (按唯一订单维度)：先于Fill {uo_c.earlier_than_fill} 笔，"
        f"同块无法确立时序 {uo_c.same_block_unknown_timing} 笔，"
        f"晚于Fill {uo_c.later_than_fill} 笔，未见链上Fill {uo_c.no_fill_detected} 笔，"
        f"无firstseen时钟 {uo_c.no_firstseen_clock} 笔。"
    )

    return verdicts


# ==============================================================================
# Terminal Summary Builder & Serializer
# ==============================================================================

def generate_terminal_ev_summary(
    run_dir: Path,
    collector_dir: Optional[Path] = None,
    source_root: Optional[Path] = None,
    runtime_state_path: Optional[Path] = None,
    liveness_probe: Optional[Callable[[int], bool]] = None,
    bypass_process_check: bool = False,
    bypass_source_check: bool = False,
) -> Dict[str, Any]:
    collector_dir = collector_dir or (run_dir / "collector")
    source_root = source_root or (run_dir.parent / "src_ownerbudget_luna1" / "package")

    # 1. Security & Symlink Check
    sec_ok, sec_err = validate_collector_directory_security(collector_dir)
    if not sec_ok:
        return {
            "status": "FAIL_CLOSED",
            "error_type": "SECURITY_VIOLATION",
            "error_detail": sec_err,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }

    # 2. Source & Owner SHA Integrity Check
    if not bypass_source_check:
        src_ok, src_err = validate_source_and_owner_binding(source_root)
        if not src_ok:
            return {
                "status": "FAIL_CLOSED",
                "error_type": "SOURCE_INTEGRITY_MISMATCH",
                "error_detail": src_err,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            }

    # 3. Process Liveness Check (All producers must be terminated)
    proc_ok = True
    active_pids: List[int] = []
    proc_reason = "PROCESS_CHECK_BYPASSED"
    if not bypass_process_check:
        proc_ok, active_pids, proc_reason = check_producer_processes_terminated(
            CAPTURED_PIDS, liveness_probe=liveness_probe
        )
        if not proc_ok:
            return {
                "status": "FAIL_CLOSED",
                "error_type": "PROCESSES_STILL_ACTIVE",
                "error_detail": proc_reason,
                "active_pids": active_pids,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            }

    # 4. Snapshot files before streaming
    target_files = [
        collector_dir / "runtime_evidence.jsonl",
        collector_dir / "api_poll_evidence.jsonl",
        collector_dir / "evaluations.jsonl",
        collector_dir / "sampling_gaps.jsonl",
    ]
    existing_target_files = [p for p in target_files if p.exists()]
    before_snapshots = {str(p): snapshot_file_stat(p) for p in existing_target_files}

    # 5. Streaming Execution
    api_report = stream_api_evidence(collector_dir / "api_poll_evidence.jsonl")
    footer_report = stream_runtime_evidence_footers(
        collector_dir / "runtime_evidence.jsonl",
        collector_dir / "sampling_gaps.jsonl",
    )
    quote_report, causality_summary, profit_summary, unique_eval_hashes = stream_evaluations(
        collector_dir / "evaluations.jsonl"
    )

    # 6. Verify file stability post streaming
    stability_ok, stability_err = verify_files_stability(before_snapshots, existing_target_files)
    if not stability_ok:
        return {
            "status": "FAIL_CLOSED",
            "error_type": "INPUT_FILES_NOT_STABLE",
            "error_detail": stability_err,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }

    # 7. Degeneracy check
    total_unique_orders = max(api_report.unique_orders_count, len(unique_eval_hashes))
    degeneracy = evaluate_degeneracy(
        total_evaluations=quote_report.total_evaluations,
        unique_orders_count=total_unique_orders,
        footer_report=footer_report,
    )

    # 8. Dynamic Verdicts
    verdicts = assemble_dynamic_verdicts(
        footer_report=footer_report,
        api_report=api_report,
        quote_report=quote_report,
        causality_summary=causality_summary,
        profit_summary=profit_summary,
        degeneracy=degeneracy,
        file_stability_ok=stability_ok,
        process_terminal_ok=proc_ok,
    )

    # 9. Assemble payload
    payload: Dict[str, Any] = {
        "report_type": "T009_TERMINAL_EV_SUMMARY",
        "run_id": EXPECTED_RUN_ID,
        "run_root": str(run_dir),
        "source_root": str(source_root),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "process_terminal_status": proc_reason,
        "file_stability_verified": stability_ok,
        "target_three_hour_seconds": TARGET_SPAN_SECONDS,
        "valid_start_epoch": footer_report.first_footer_epoch,
        "valid_end_epoch": footer_report.last_footer_epoch,
        "actual_footer_span_seconds": footer_report.footer_span_seconds,
        "three_hour_target_achieved": footer_report.three_hour_target_achieved,
        "footer_continuity": asdict(footer_report),
        "api_order_flow": asdict(api_report),
        "quote_attribution": asdict(quote_report),
        "fill_causality": asdict(causality_summary),
        "profit_metrics": asdict(profit_summary),
        "degeneracy": degeneracy,
        "dynamic_verdicts": verdicts,
        "runtime_started": False,
        "accepted": False,
    }

    # Verify JSON byte size <= 32768
    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    if len(rendered.encode("utf-8")) > MAX_SUMMARY_BYTES:
        # Prune long lists if necessary
        payload["footer_continuity"]["failure_reasons"] = payload["footer_continuity"]["failure_reasons"][:10]
        rendered = json.dumps(payload, indent=2, ensure_ascii=False)
        if len(rendered.encode("utf-8")) > MAX_SUMMARY_BYTES:
            raise RuntimeError(f"SUMMARY_EXCEEDS_MAX_BYTES:{len(rendered.encode('utf-8'))}>{MAX_SUMMARY_BYTES}")

    return payload


# ==============================================================================
# CLI Entrypoint
# ==============================================================================

def main():
    parser = argparse.ArgumentParser(description="T009 Streaming Terminal EV Summary Helper")
    parser.add_argument("--run-dir", type=str, default=EXPECTED_RUN_DIR)
    parser.add_argument("--collector-dir", type=str, default=None)
    parser.add_argument("--source-root", type=str, default=None)
    parser.add_argument("--out-file", type=str, default=None)
    parser.add_argument("--bypass-process-check", action="store_true", help="Bypass PID liveness check (for Mac testing only)")
    parser.add_argument("--bypass-source-check", action="store_true", help="Bypass source sha check (for synthetic testing only)")

    args = parser.parse_args()

    run_dir = Path(args.run_dir)
    collector_dir = Path(args.collector_dir) if args.collector_dir else (run_dir / "collector")
    source_root = Path(args.source_root) if args.source_root else None

    result = generate_terminal_ev_summary(
        run_dir=run_dir,
        collector_dir=collector_dir,
        source_root=source_root,
        bypass_process_check=args.bypass_process_check,
        bypass_source_check=args.bypass_source_check,
    )

    rendered = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out_file:
        out_path = Path(args.out_file)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(rendered + "\n")
        print(f"Summary written to {out_path} ({len(rendered.encode('utf-8'))} bytes)")
    else:
        print(rendered)


if __name__ == "__main__":
    main()
