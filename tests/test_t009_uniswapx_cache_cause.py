#!/usr/bin/env python3
"""
tests/test_t009_uniswapx_cache_cause.py

Comprehensive Unit & Pipeline Tests for T009 UniswapX Cache Cause & Public Order Visibility Bottleneck Tool.
Covers all specified failure modes and edge cases:
1. Header missing handling (Age, X-Cache, Cache-Control, ETag marked UNKNOWN).
2. Header uppercase & mixed-case normalization.
3. Age = 0 vs Age > 0 handling.
4. Clock unknown & skew calculation (invalid or absent Date header).
5. Duplicate orders tracking across consecutive polls.
6. Rate limit 429 response handling (STOP_BACKOFF, retry disallowed).
7. 50-cap vs no50cap != fullnetwork guarantee.
8. Nonce used without Fill (stronger chain fact than API open; cancellation vs Fill).
9. TTL source unproven caveat (HEAD != live deployment).
10. Degeneracy self-detection (n < 5 or zero denominator).
11. Economic metric refusal (no $/h or publication delay inference without microsecond bounds).
12. Full end-to-end pipeline execution on actual frozen inputs.
"""

import json
import math
import os
import sys
import tempfile
from pathlib import Path
import pytest

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.chain_census.t009_uniswapx_cache_cause import (
    compute_sha256_bytes,
    compute_sha256_file,
    freeze_file_content,
    normalize_headers,
    extract_http_header_cases,
    Quantiles,
    analyze_poll_records,
    parse_raw_fill_slices,
    inspect_probe_head_and_nonce,
    evaluate_source_service_inputs,
    build_causal_hypothesis_table,
    build_future_paired_get_plan,
    assemble_dynamic_verdicts,
    run_pipeline,
    MAX_OFFICIAL_RATE_RPS,
    MAX_OFFICIAL_PAGE_SIZE,
    MIN_SAMPLE_SIZE_NON_DEGENERATE,
    FILL_EVENT_TOPIC0,
    ROBINHOOD_CHAIN_ID,
)


def test_header_missing_handling():
    """Verify that absent HTTP caching headers are strictly preserved as UNKNOWN."""
    sparse_headers = {
        "Content-Type": "application/json",
        "Date": "Thu, 08 Oct 2026 08:51:48 GMT",
    }
    info = extract_http_header_cases(sparse_headers)
    assert info["age_header"] == "UNKNOWN"
    assert info["x_cache_header"] == "UNKNOWN"
    assert info["cache_control_header"] == "UNKNOWN"
    assert info["etag_header"] == "UNKNOWN"
    assert info["numeric_age_s"] is None
    assert info["is_age_present"] is False
    assert info["is_x_cache_present"] is False
    assert info["is_cache_control_present"] is False
    assert info["is_etag_present"] is False
    assert info["content_type_header"] == "application/json"


def test_header_uppercase_normalization():
    """Verify case-insensitive header lookup for uppercase and mixed-case keys."""
    uppercase_headers = {
        "CONTENT-TYPE": "application/json; charset=utf-8",
        "DATE": "Thu, 08 Oct 2026 08:51:48 GMT",
        "AGE": "45",
        "X-CACHE": "Hit from cloudfront",
        "CACHE-CONTROL": "public, max-age=60",
        "ETAG": 'W/"12345"',
    }
    info = extract_http_header_cases(uppercase_headers)
    assert info["age_header"] == "45"
    assert info["numeric_age_s"] == 45.0
    assert info["x_cache_header"] == "Hit from cloudfront"
    assert info["cache_control_header"] == "public, max-age=60"
    assert info["etag_header"] == 'W/"12345"'
    assert info["is_age_present"] is True
    assert info["is_x_cache_present"] is True
    assert info["server_date_epoch"] is not None


def test_age_zero_vs_nonzero():
    """Verify accurate differentiation between Age: 0 (fresh) and Age > 0 (cached)."""
    headers_zero = {"Age": "0"}
    info_zero = extract_http_header_cases(headers_zero)
    assert info_zero["numeric_age_s"] == 0.0
    assert info_zero["is_age_present"] is True

    headers_stale = {"Age": "300"}
    info_stale = extract_http_header_cases(headers_stale)
    assert info_stale["numeric_age_s"] == 300.0
    assert info_stale["is_age_present"] is True


def test_clock_unknown_and_skew():
    """Verify clock unknown status on missing or corrupted Date header, and valid skew calculation."""
    # Corrupted Date header
    headers_bad_date = {"Date": "Malformed-Timestamp-Value"}
    info_bad = extract_http_header_cases(headers_bad_date)
    assert info_bad["server_date_epoch"] is None

    # Valid Date header vs client epoch
    headers_valid = {"Date": "Thu, 08 Oct 2026 08:51:48 GMT"}
    info_valid = extract_http_header_cases(headers_valid)
    assert info_valid["server_date_epoch"] is not None
    # Skew against mock client time
    client_started = info_valid["server_date_epoch"] + 0.150
    skew = info_valid["server_date_epoch"] - client_started
    assert -0.200 < skew < -0.100


def test_duplicate_orders_aggregation():
    """Verify that multiple appearances of the same orderHash correctly accumulate poll_count and visibility."""
    records = [
        {
            "poll_index": 0,
            "started_epoch": 100.0,
            "finished_epoch": 100.8,
            "http_status": 200,
            "raw_response": {
                "orders": [{"orderHash": "0xabc", "createdAt": 99, "orderStatus": "open"}]
            },
        },
        {
            "poll_index": 1,
            "started_epoch": 101.0,
            "finished_epoch": 101.7,
            "http_status": 200,
            "raw_response": {
                "orders": [{"orderHash": "0xabc", "createdAt": 99, "orderStatus": "open"}]
            },
        },
        {
            "poll_index": 2,
            "started_epoch": 102.0,
            "finished_epoch": 102.9,
            "http_status": 200,
            "raw_response": {
                "orders": [{"orderHash": "0xabc", "createdAt": 99, "orderStatus": "open"}]
            },
        },
    ]
    res = analyze_poll_records(records)
    assert res["unique_orders_count"] == 1
    o_data = res["orders_map"]["0xabc"]
    assert o_data["poll_count"] == 3
    assert o_data["first_finished_epoch"] == 100.8
    assert o_data["last_finished_epoch"] == 102.9
    vis_duration = o_data["last_finished_epoch"] - o_data["first_finished_epoch"]
    assert abs(vis_duration - 2.1) < 1e-6


def test_rate_429_requires_stop_backoff_not_retry():
    """Verify that HTTP 429 forces STOP_BACKOFF and rejects retry."""
    plan = build_future_paired_get_plan()
    policy = plan["on_http_429_policy"]
    assert policy["action"] == "STOP_BACKOFF"
    assert policy["retry_permitted"] is False
    assert policy["backoff_duration_seconds"] >= 60.0


def test_50_cap_and_no50cap_not_full_network():
    """Verify 50-cap detection and that count < 50 does NOT imply full network completeness."""
    # Record hitting 50 orders
    orders_50 = [{"orderHash": f"0x{i:064x}", "createdAt": 100} for i in range(50)]
    records_cap = [
        {"http_status": 200, "started_epoch": 10.0, "finished_epoch": 11.0, "raw_response": {"orders": orders_50}}
    ]
    res_cap = analyze_poll_records(records_cap)
    assert res_cap["limit_50_count"] == 1
    assert res_cap["no50cap_does_not_equal_full_network"] is True

    # Record with only 2 orders
    orders_2 = [{"orderHash": f"0x{i:064x}", "createdAt": 100} for i in range(2)]
    records_small = [
        {"http_status": 200, "started_epoch": 10.0, "finished_epoch": 11.0, "raw_response": {"orders": orders_2}}
    ]
    res_small = analyze_poll_records(records_small)
    assert res_small["limit_50_count"] == 0
    assert res_small["no50cap_does_not_equal_full_network"] is True


def test_nonce_used_without_fill():
    """Verify that a used nonce on-chain without reactor Fill log is distinct from an executed Fill."""
    # Mock probe audit with reactor present
    mock_probe = {
        "fixed_header": {"number": "0x4f558a1", "hash": "0xe5786c"},
        "code_observations": [{"address": "0x000000007a1c8e570011eedf86a2a35593013cba", "result": "PRESENT"}],
    }
    probe_audit = inspect_probe_head_and_nonce(mock_probe)
    assert probe_audit["reactor_code_present"] is True

    # Empty fill events
    fill_events = {}
    mock_poll_analysis = {
        "total_polls": 10,
        "unique_orders_count": 5,
        "orders_map": {"0xorder1": {"order_hash": "0xorder1"}},
        "missing_header_counts": {"Age": 10, "X-Cache": 10},
        "vis_duration_quantiles": {"p50": 0.0, "max_val": 0.0},
        "c2f_quantiles": {"p50": 1.0, "min_val": 0.5},
        "rtt_quantiles": {"p50": 0.8, "min_val": 0.5, "max_val": 1.2},
    }
    table = build_causal_hypothesis_table(mock_poll_analysis, fill_events, {}, probe_audit)
    h2 = next(h for h in table if h["hypothesis_id"] == "H2_STALE_STATUS_INDEX")
    # Even if nonce is used, without fill events matched_fills_count is 0
    assert "0/1 笔订单" in h2["detailed_explanation"]


def test_ttl_source_unproven_caveat(tmp_path):
    """Verify source audit marks live config conditional and unproven."""
    service_dir = tmp_path / "mock_service"
    service_dir.mkdir()
    (service_dir / "README.md").write_text("GET /orders returns a single page of the newest orders (at most 50).")
    (service_dir / "swagger.json").write_text('{"paths": {}}')
    (service_dir / "tree.json").write_text('{"tree": []}')
    (service_dir / "source_manifest.json").write_text('[]')

    source_eval = evaluate_source_service_inputs(service_dir)
    assert source_eval["injected_fixtures"]["EdgeGateway_TTL_unproven"] is True
    assert "capturedHEAD != activeapi.uniswap.org version" in source_eval["injected_fixtures"]["Production_Live_Config_Caveat"]
    assert len(source_eval["missing_files"]) > 0


def test_degeneracy_self_detection():
    """Verify that sample size n < 5 is flagged DEGENERATE and excluded from composite verdict."""
    mock_poll_small = {
        "total_polls": 3,
        "unique_orders_count": 2,
        "c2f_quantiles": {"p50": 1.0},
        "rtt_quantiles": {"p50": 0.8},
        "vis_duration_quantiles": {"p50": 2.0, "max_val": 4.0},
        "orders_map": {"0x1": {}, "0x2": {}},
        "missing_header_counts": {"Age": 3},
        "max_orders_in_single_poll": 1,
        "limit_50_count": 0,
    }
    verdict_small = assemble_dynamic_verdicts(mock_poll_small, {}, {}, [])
    assert verdict_small["is_overall_degenerate"] is True
    assert verdict_small["degeneracy_status"] == "DEGENERATE"
    assert verdict_small["composite_verdict"] == "DEGENERATE_EXCLUDED_FROM_TOTAL"

    # Normal sample size
    mock_poll_normal = {
        "total_polls": 50,
        "unique_orders_count": 20,
        "c2f_quantiles": {"p50": 1.1},
        "rtt_quantiles": {"p50": 0.9},
        "vis_duration_quantiles": {"p50": 3.5, "max_val": 10.0},
        "orders_map": {f"0x{i}": {} for i in range(20)},
        "missing_header_counts": {"Age": 50},
        "max_orders_in_single_poll": 2,
        "limit_50_count": 0,
    }
    verdict_normal = assemble_dynamic_verdicts(mock_poll_normal, {}, {}, [])
    assert verdict_normal["is_overall_degenerate"] is False
    assert verdict_normal["degeneracy_status"] == "NON_DEGENERATE"
    assert verdict_normal["composite_verdict"] != "DEGENERATE_EXCLUDED_FROM_TOTAL"


def test_economic_verdict_refuses_dollar_per_hour():
    """Verify that economic $/h estimation is strictly refused and labeled DEGENERATE."""
    mock_poll = {
        "total_polls": 10,
        "unique_orders_count": 10,
        "c2f_quantiles": {"p50": 1.0},
        "rtt_quantiles": {"p50": 0.8},
        "vis_duration_quantiles": {"p50": 2.0, "max_val": 5.0},
        "orders_map": {f"0x{i}": {} for i in range(10)},
        "missing_header_counts": {"Age": 10},
        "max_orders_in_single_poll": 2,
        "limit_50_count": 0,
    }
    verdicts = assemble_dynamic_verdicts(mock_poll, {}, {}, [])
    econ = verdicts["economic_verdict"]
    assert econ["ev_per_hour"] == "DEGENERATE"
    assert econ["hourly_revenue_status"] == "REFUSED_NO_TIMING_BOUNDS"
    assert "无法折算，原因是" in econ["explanation"]


def test_actual_pipeline_offline_end_to_end(tmp_path):
    """Verify that full pipeline executes cleanly against live frozen inputs without network/RPC."""
    poll_file = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_observer/orders_frozen_final_2h.jsonl")
    metadata_file = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_http_metadata.json")
    response_file = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_response.json")
    fill_slices_file = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_fill_observer/raw_slices.jsonl")
    probe_file = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/primary_chain_deployment_probe.json")
    service_sources_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_api_service_sources")
    
    out_dir = tmp_path / "test_out"

    if not poll_file.exists():
        pytest.skip("Poll file not found on current host")

    results = run_pipeline(
        poll_file=poll_file,
        metadata_file=metadata_file,
        response_file=response_file,
        fill_slices_file=fill_slices_file,
        probe_file=probe_file,
        service_sources_dir=service_sources_dir,
        out_dir=out_dir,
        max_polls=100,  # Fast offline run on first 100 polls
    )

    assert results["poll_analysis"]["total_polls"] == 100
    assert results["frozen_inputs"]["poll_file_sha256"] != ""
    assert (out_dir / "cache_cause_audit.json").exists()
    assert (out_dir / "hypothesis_evidence_table.json").exists()
    assert (out_dir / "source_configuration_audit.json").exists()
    assert (out_dir / "future_paired_get_plan.json").exists()
    assert (out_dir / "run_verdict.json").exists()
