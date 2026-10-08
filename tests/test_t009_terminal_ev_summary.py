"""
tests/test_t009_terminal_ev_summary.py

Comprehensive test suite for T009 Standard Library Streaming Terminal EV Summary Helper.
Enforces:
1. Strict failclosed guards (active PIDs, symlinks, source mismatch, file instability).
2. Block footer continuity & 3h span verification (dup, gap, reorg, sampling gaps).
3. Authentic schema parsing for API, route quoting, profit isolation (no gross as net),
   and fill causality classification (earlier, same-block unknown, later, no-fill).
4. Metric degeneracy guard (n < 5 marked DEGENERATE and excluded from overall verdict).
5. Dynamic verdict generation without hardcoded sentences.
6. JSON byte constraint <= 32768 bytes.
7. Pure local fixtures; retain all fixtures (no cleanup).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.chain_census.t009_terminal_ev_summary import (
    EXPECTED_RUN_ID,
    EXPECTED_SOURCE_HASH,
    EXPECTED_OWNER_HASH,
    CAPTURED_PIDS,
    TARGET_SPAN_SECONDS,
    MAX_SUMMARY_BYTES,
    calculate_sha256,
    check_producer_processes_terminated,
    validate_collector_directory_security,
    validate_source_and_owner_binding,
    verify_files_stability,
    snapshot_file_stat,
    stream_api_evidence,
    stream_runtime_evidence_footers,
    stream_evaluations,
    evaluate_degeneracy,
    assemble_dynamic_verdicts,
    generate_terminal_ev_summary,
    FooterContinuityReport,
    ApiMetricsReport,
    QuoteAttributionReport,
    ProfitSummary,
    OrderLevelCausalitySummary,
)


# ==============================================================================
# 1. Process Liveness & Security Guards Tests
# ==============================================================================

def test_process_liveness_failclosed_when_pids_active():
    """Verify that if any producer process is still active, reading earnings is rejected."""
    # Simulate pid 685663 (collector) still running
    mock_probe = lambda pid: pid == 685663
    ok, active_pids, reason = check_producer_processes_terminated(
        CAPTURED_PIDS, liveness_probe=mock_probe
    )
    assert ok is False
    assert 685663 in active_pids
    assert "PRODUCER_PROCESSES_STILL_ACTIVE" in reason

    # When all exited
    mock_probe_all_dead = lambda pid: False
    ok, active_pids, reason = check_producer_processes_terminated(
        CAPTURED_PIDS, liveness_probe=mock_probe_all_dead
    )
    assert ok is True
    assert len(active_pids) == 0
    assert reason == "ALL_PRODUCER_PROCESSES_TERMINATED"


def test_collector_dir_security_rejects_symlinks(tmp_path: Path):
    """Verify that any symlink in the collector directory is rejected fail-closed."""
    coll_dir = tmp_path / "collector"
    coll_dir.mkdir(parents=True, exist_ok=True)
    real_file = coll_dir / "evaluations.jsonl"
    real_file.write_text("{}\n", encoding="utf-8")

    # Valid directory
    ok, err = validate_collector_directory_security(coll_dir)
    assert ok is True
    assert err is None

    # Create symlink inside collector directory
    target = tmp_path / "outside.txt"
    target.write_text("hello", encoding="utf-8")
    link = coll_dir / "symlink_file.jsonl"
    link.symlink_to(target)

    ok, err = validate_collector_directory_security(coll_dir)
    assert ok is False
    assert "REJECTED_SYMLINK_DETECTED" in err


def test_source_and_owner_binding_validation(tmp_path: Path):
    """Verify that source collector and owner SHA256 are strictly verified."""
    src_root = tmp_path / "package"
    census_dir = src_root / "tools" / "chain_census"
    census_dir.mkdir(parents=True, exist_ok=True)

    collector_file = census_dir / "t009_shadowfiller.py"
    owner_file = census_dir / "t009_nodeactivate_owner.py"

    collector_file.write_text("# synthetic collector\n", encoding="utf-8")
    owner_file.write_text("# synthetic owner\n", encoding="utf-8")

    # Mismatch with expected authentic SHAs
    ok, err = validate_source_and_owner_binding(src_root)
    assert ok is False
    assert "SOURCE_COLLECTOR_HASH_MISMATCH" in err

    # Now verify with actual repo source root
    repo_src_root = REPO_ROOT
    ok_repo, err_repo = validate_source_and_owner_binding(repo_src_root)
    assert ok_repo is True
    assert err_repo is None


def test_file_stability_guard_detects_mutation(tmp_path: Path):
    """Verify that mutation during streaming is detected and rejected."""
    test_file = tmp_path / "evaluations.jsonl"
    test_file.write_text('{"a": 1}\n', encoding="utf-8")

    before = {str(test_file): snapshot_file_stat(test_file)}

    # Modify file
    time.sleep(0.01)
    test_file.write_text('{"a": 1}\n{"b": 2}\n', encoding="utf-8")

    ok, err = verify_files_stability(before, [test_file])
    assert ok is False
    assert "FILE_SIZE_MUTATED" in err


# ==============================================================================
# 2. Footer Continuity & 3h Target Tests
# ==============================================================================

def test_footer_continuity_success_and_three_hour_achieved(tmp_path: Path):
    """Verify clean 3h continuous footers pass without gaps or reorgs."""
    evidence_file = tmp_path / "runtime_evidence.jsonl"
    start_epoch = 1791490000.0
    end_epoch = start_epoch + 10900.0  # > 10800s

    footers = [
        {"type": "block_footer", "block_number": 100, "status": "COMPLETE", "complete": True, "epoch": start_epoch},
        {"type": "block_footer", "block_number": 101, "status": "COMPLETE", "complete": True, "epoch": start_epoch + 100.0},
        {"type": "block_footer", "block_number": 102, "status": "COMPLETE", "complete": True, "epoch": end_epoch},
    ]
    with open(evidence_file, "w", encoding="utf-8") as f:
        for foot in footers:
            f.write(json.dumps(foot) + "\n")

    report = stream_runtime_evidence_footers(evidence_file)
    assert report.is_continuous is True
    assert report.complete_footers_count == 3
    assert report.gap_count == 0
    assert report.dup_count == 0
    assert report.reorg_count == 0
    assert report.footer_span_seconds == 10900.0
    assert report.three_hour_target_achieved is True


def test_footer_continuity_counterexamples(tmp_path: Path):
    """Verify detection of gaps, duplicates, reorgs, and incomplete footers."""
    evidence_file = tmp_path / "runtime_evidence.jsonl"
    gaps_file = tmp_path / "sampling_gaps.jsonl"

    footers = [
        {"type": "block_footer", "block_number": 100, "status": "COMPLETE", "complete": True, "epoch": 1000.0},
        {"type": "block_footer", "block_number": 100, "status": "COMPLETE", "complete": True, "epoch": 1002.0},  # DUP
        {"type": "block_footer", "block_number": 105, "status": "COMPLETE", "complete": True, "epoch": 1010.0},  # GAP
        {"type": "block_footer", "block_number": 103, "status": "COMPLETE", "complete": True, "epoch": 1015.0},  # REORG
        {"type": "block_footer", "block_number": 104, "status": "INCOMPLETE", "complete": False, "epoch": 1020.0}, # INCOMPLETE
    ]
    with open(evidence_file, "w", encoding="utf-8") as f:
        for foot in footers:
            f.write(json.dumps(foot) + "\n")

    gaps_file.write_text(json.dumps({"epoch": 1005.0, "reason": "HEALTH_GUARD_STOP"}) + "\n")

    report = stream_runtime_evidence_footers(evidence_file, gaps_file)
    assert report.is_continuous is False
    assert report.dup_count == 1
    assert report.gap_count == 1
    assert report.reorg_count == 1
    assert report.incomplete_footers_count == 1
    assert report.sampling_gaps_count == 1
    assert report.three_hour_target_achieved is False


def test_footer_span_insufficient_duration(tmp_path: Path):
    """Verify that span < 10800s correctly rejects 3h achievement."""
    evidence_file = tmp_path / "runtime_evidence.jsonl"
    start_epoch = 1791490000.0
    end_epoch = start_epoch + 3600.0  # only 1h

    footers = [
        {"type": "block_footer", "block_number": 100, "status": "COMPLETE", "complete": True, "epoch": start_epoch},
        {"type": "block_footer", "block_number": 101, "status": "COMPLETE", "complete": True, "epoch": end_epoch},
    ]
    with open(evidence_file, "w", encoding="utf-8") as f:
        for foot in footers:
            f.write(json.dumps(foot) + "\n")

    report = stream_runtime_evidence_footers(evidence_file)
    assert report.is_continuous is True
    assert report.footer_span_seconds == 3600.0
    assert report.three_hour_target_achieved is False


# ==============================================================================
# 3. API Metrics & Hourly Order Rate Tests
# ==============================================================================

def test_stream_api_evidence_metrics(tmp_path: Path):
    """Verify API streaming parses unique order hashes and calculates hourly rate with valid denominator."""
    api_file = tmp_path / "api_poll_evidence.jsonl"
    start_t = 1000.0
    end_t = 4600.0  # 3600s span

    lines = [
        {"type": "api_response", "requested_epoch": start_t, "received_epoch": start_t,
         "orders": [{"orderHash": "0x1111"}, {"orderHash": "0x2222"}]},
        {"type": "api_response", "requested_epoch": 2000.0, "received_epoch": 2000.0,
         "orders": [{"orderHash": "0x2222"}, {"orderHash": "0x3333"}]},  # 0x2222 dup
        {"type": "api_poll_error", "error": "TIMEOUT"},
        {"type": "api_response", "requested_epoch": end_t, "received_epoch": end_t,
         "orders": [{"orderHash": "0x4444"}]},
    ]
    with open(api_file, "w", encoding="utf-8") as f:
        for item in lines:
            f.write(json.dumps(item) + "\n")

    report = stream_api_evidence(api_file)
    assert report.total_polls == 4
    assert report.successful_polls == 3
    assert report.failed_polls == 1
    assert report.total_orders_seen_across_polls == 5
    assert report.unique_orders_count == 4
    assert report.poll_span_seconds == 3600.0
    # 4 unique orders in 3600s => exactly 4.0 orders/hour
    assert report.unique_orders_per_hour == pytest.approx(4.0, 1e-4)


# ==============================================================================
# 4. Evaluation Streaming, Profit Isolation & Fill Causality Tests
# ==============================================================================

def test_evaluations_profit_isolation_and_fill_causality(tmp_path: Path):
    """
    Verify:
    1. Gross profit is not equated with net profit.
    2. Gas unmeasured keeps net profit typed Unknown.
    3. Fill causality correctly classifies earlier, same-block unknown, later, no-fill.
    """
    eval_file = tmp_path / "evaluations.jsonl"
    evals = [
        # Order 1: Gross positive, but gas unmeasured -> net positive verified is 0
        {
            "order_hash": "0xaaa1",
            "block_number": 100,
            "best_quote_out_raw": 1050000000000000000,
            "gross_spread_raw": 50000000000000000,
            "is_gross_positive": True,
            "gas_status": "GAS_UNMEASURED",
            "can_claim_net_positive": False,
            "route_used": "DIRECT",
            "on_chain_fill_detected": True,
            "fill_timestamp": 2005.0,
            "quote_completed_timestamp": 2001.0,
            "would_discover_first": True,
        },
        # Order 2: Same block fill -> intra-block sequence unknown
        {
            "order_hash": "0xaaa2",
            "block_number": 101,
            "best_quote_out_raw": 2000000000000000000,
            "gross_spread_raw": 10000000000000000,
            "is_gross_positive": True,
            "gas_status": "GAS_UNMEASURED",
            "can_claim_net_positive": False,
            "route_used": "TWO_HOP",
            "on_chain_fill_detected": True,
            "fill_timestamp": 2010.0,
            "quote_completed_timestamp": 2010.0,
            "would_discover_first": False,
        },
        # Order 3: Late evaluation -> later than fill
        {
            "order_hash": "0xaaa3",
            "block_number": 102,
            "best_quote_out_raw": 1000,
            "gross_spread_raw": -50,
            "is_gross_positive": False,
            "gas_status": "GAS_UNMEASURED",
            "route_used": "DIRECT",
            "on_chain_fill_detected": True,
            "fill_timestamp": 2015.0,
            "quote_completed_timestamp": 2020.0,
            "is_late_evaluation": True,
        },
        # Order 4: No fill on-chain
        {
            "order_hash": "0xaaa4",
            "block_number": 103,
            "best_quote_out_raw": None,
            "gross_spread_raw": None,
            "is_gross_positive": False,
            "gas_status": "GAS_UNMEASURED",
            "route_used": None,
            "missing_quote_reason": "EXCLUSIVE_BLOCKED",
            "on_chain_fill_detected": False,
        },
        # Order 5: Native wrapper missing proof
        {
            "order_hash": "0xaaa5",
            "block_number": 104,
            "best_quote_out_raw": 0,
            "gross_spread_raw": None,
            "is_gross_positive": False,
            "gas_status": "GAS_UNMEASURED",
            "route_used": None,
            "missing_quote_reason": "NATIVE_WRAPPER_MISSING_PROOF",
            "on_chain_fill_detected": False,
        },
    ]

    with open(eval_file, "w", encoding="utf-8") as f:
        for ev in evals:
            f.write(json.dumps(ev) + "\n")

    quote_report, causality_summary, profit_summary, unique_hashes = stream_evaluations(eval_file)

    assert quote_report.total_evaluations == 5
    assert quote_report.successful_quotes_count == 3
    assert quote_report.failed_quotes_count == 2
    assert quote_report.route_distribution == {"DIRECT": 2, "TWO_HOP": 1, "NONE": 2}
    assert "EXCLUSIVE_BLOCKED" in quote_report.missing_quote_reasons
    assert "NATIVE_WRAPPER_MISSING_PROOF" in quote_report.missing_quote_reasons

    # Profit verification
    assert profit_summary.gross_positive_records_count == 2
    assert profit_summary.gross_positive_unique_orders_count == 2
    assert profit_summary.gross_spread_sample_raw == "50000000000000000"
    assert profit_summary.net_positive_verified_count == 0  # Strict zero: gas unmeasured
    assert profit_summary.net_profit_status == "UNKNOWN_MISSING_EXACTCALL_GAS_AND_FEE_PROOF"

    # Causality verification (unique order level)
    uo = causality_summary.by_unique_order
    assert uo.earlier_than_fill == 1
    assert uo.same_block_unknown_timing == 1
    assert uo.later_than_fill == 1
    assert uo.no_fill_detected == 2
    assert uo.no_firstseen_clock == 0


# ==============================================================================
# 5. Degeneracy & Dynamic Verdicts Tests
# ==============================================================================

def test_degeneracy_detection_for_small_n():
    """Verify that sample count < 5 triggers DEGENERATE and exclusion from overall verdict."""
    foot_rep = FooterContinuityReport(is_continuous=True, complete_footers_count=3)
    degen = evaluate_degeneracy(total_evaluations=3, unique_orders_count=2, footer_report=foot_rep)

    assert degen["is_degenerate"] is True
    assert degen["status"] == "DEGENERATE"
    assert degen["excluded_from_overall_verdict"] is True
    assert len(degen["reasons"]) >= 2


def test_dynamic_verdicts_assembly_no_static_sentences():
    """Verify verdicts are dynamically assembled strictly from variables."""
    foot_rep = FooterContinuityReport(
        is_continuous=True,
        first_block_number=1000,
        last_block_number=2000,
        complete_footers_count=1001,
        footer_span_seconds=10900.0,
        three_hour_target_achieved=True,
    )
    api_rep = ApiMetricsReport(unique_orders_count=50)
    quote_rep = QuoteAttributionReport(
        total_evaluations=100, successful_quotes_count=80, failed_quotes_count=20, quote_success_rate=0.80
    )
    causality = OrderLevelCausalitySummary()
    causality.by_unique_order.earlier_than_fill = 5
    causality.by_unique_order.same_block_unknown_timing = 10
    causality.by_unique_order.later_than_fill = 15
    causality.by_unique_order.no_fill_detected = 20
    profit = ProfitSummary(gross_positive_records_count=25, gross_positive_unique_orders_count=10)
    degeneracy = {"is_degenerate": False, "status": "VALID_SAMPLE", "reasons": []}

    verdicts = assemble_dynamic_verdicts(
        footer_report=foot_rep,
        api_report=api_rep,
        quote_report=quote_rep,
        causality_summary=causality,
        profit_summary=profit,
        degeneracy=degeneracy,
        file_stability_ok=True,
        process_terminal_ok=True,
    )

    full_text = "\n".join(verdicts)
    assert "达成 3 小时连续观测目标" in full_text
    assert "80.00%" in full_text
    assert "GAS_UNMEASURED" in full_text
    assert "严禁将毛利充当净利" in full_text
    assert "先于Fill 5 笔" in full_text


# ==============================================================================
# 6. End-to-End Summary & Byte Size Constraint Tests
# ==============================================================================

def test_full_pipeline_with_authentic_schema_fixtures(tmp_path: Path):
    """
    End-to-end integration test creating authentic schema files and ensuring
    summary is valid, markers are accepted=false / runtime_started=false,
    and size is <= 32768 bytes.
    """
    run_dir = tmp_path / "run"
    coll_dir = run_dir / "collector"
    coll_dir.mkdir(parents=True, exist_ok=True)

    # 1. Footers in runtime_evidence.jsonl
    start_t = 1791490000.0
    evidence_file = coll_dir / "runtime_evidence.jsonl"
    with open(evidence_file, "w", encoding="utf-8") as f:
        for i in range(10):
            f.write(json.dumps({
                "type": "block_footer",
                "block_number": 83621032 + i,
                "block_hash": f"0x{'a' * 64}",
                "status": "COMPLETE",
                "complete": True,
                "epoch": start_t + i * 1200.0,
            }) + "\n")

    # 2. API evidence
    api_file = coll_dir / "api_poll_evidence.jsonl"
    with open(api_file, "w", encoding="utf-8") as f:
        for i in range(10):
            f.write(json.dumps({
                "type": "api_response",
                "requested_epoch": start_t + i * 1000.0,
                "received_epoch": start_t + i * 1000.0,
                "orders": [{"orderHash": f"0x{'b' * 60}{i:04x}"}],
            }) + "\n")

    # 3. Evaluations
    eval_file = coll_dir / "evaluations.jsonl"
    with open(eval_file, "w", encoding="utf-8") as f:
        for i in range(10):
            f.write(json.dumps({
                "order_hash": f"0x{'b' * 60}{i:04x}",
                "block_number": 83621032 + i,
                "best_quote_out_raw": 1000000000000000000 + i * 1000,
                "gross_spread_raw": 5000000000000000 + i * 100,
                "is_gross_positive": True,
                "gas_status": "GAS_UNMEASURED",
                "can_claim_net_positive": False,
                "route_used": "DIRECT" if i % 2 == 0 else "TWO_HOP",
                "on_chain_fill_detected": False,
            }) + "\n")

    # 4. Gaps
    gaps_file = coll_dir / "sampling_gaps.jsonl"
    gaps_file.write_text("", encoding="utf-8")

    # Run summary generation (bypassing process & source checks for synthetic fixtures)
    result = generate_terminal_ev_summary(
        run_dir=run_dir,
        collector_dir=coll_dir,
        source_root=REPO_ROOT,
        bypass_process_check=True,
        bypass_source_check=True,
    )

    assert result["run_id"] == EXPECTED_RUN_ID
    assert result["accepted"] is False
    assert result["runtime_started"] is False
    assert result["three_hour_target_achieved"] is True
    assert result["api_order_flow"]["unique_orders_count"] == 10
    assert result["profit_metrics"]["gross_positive_records_count"] == 10
    assert result["profit_metrics"]["net_positive_verified_count"] == 0

    rendered = json.dumps(result, indent=2, ensure_ascii=False)
    encoded_len = len(rendered.encode("utf-8"))
    assert encoded_len <= MAX_SUMMARY_BYTES, f"Summary exceeds 32KB limit: {encoded_len} > {MAX_SUMMARY_BYTES}"
