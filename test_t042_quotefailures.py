#!/usr/bin/env python3
"""
Unit and integration tests for T042 Quote-Failures & State Provenance Audit.
"""

from pathlib import Path
import pytest

from tools.chain_census.t042_quotefailures import (
    DEFAULT_BASE_DIR,
    DEFAULT_OUT_DIR,
    EXPECTED_INPUT_SHAS,
    compute_sha256,
    resolve_inputs,
    verify_source_anchors,
    run_source_aligned_simulations,
    run_decisions_census,
    evaluate_degeneracy,
    assemble_verdicts,
)


@pytest.fixture(scope="module")
def input_files():
    paths = resolve_inputs(DEFAULT_BASE_DIR)
    for name, p in paths.items():
        assert p.exists(), f"Input file missing: {p}"
    return paths


def test_input_shas_integrity(input_files):
    for key, expected_sha in EXPECTED_INPUT_SHAS.items():
        act = compute_sha256(input_files[key])
        assert act == expected_sha, f"SHA mismatch for {key}: expected {expected_sha}, got {act}"


def test_source_anchors_exact_verification(input_files):
    anchors = verify_source_anchors(input_files)
    assert len(anchors) == 9
    for a in anchors:
        assert a.verified, f"Anchor failed in {a.file_key}: {a.notes}"
        assert a.actual_line_range[0] > 0
        assert a.actual_line_range[1] >= a.actual_line_range[0]


def test_injected_simulations_all_sample_errors_vs_valid_zero_profit():
    sims = run_source_aligned_simulations()
    by_scen = {s.scenario: s for s in sims}

    # All sample errors
    s_err = by_scen["all_samples_failed_quoter_error"]
    assert s_err.state_complete_declared is True
    assert s_err.best_quote_is_none is True
    assert s_err.legs_out == ["0", "0", "0"]
    assert s_err.gross_raw == "-1"
    assert s_err.state_incomplete_reason is None

    # Valid zero profit
    s_zero = by_scen["valid_quote_zero_gross_profit"]
    assert s_zero.state_complete_declared is True
    assert s_zero.best_quote_is_none is False
    assert s_zero.legs_out == ["1050", "1020", "1000"]
    assert s_zero.gross_raw == "0"
    assert s_zero.state_incomplete_reason is None


def test_injected_simulations_partial_edge_failure():
    sims = run_source_aligned_simulations()
    by_scen = {s.scenario: s for s in sims}

    s_part = by_scen["partial_edge_leg2_zero_out"]
    assert s_part.state_complete_declared is True
    assert s_part.best_quote_is_none is True
    assert s_part.legs_out == ["0", "0", "0"]
    assert s_part.gross_raw == "-1"


def test_cached_sqrt_ignored_if_state_overrides():
    sims = run_source_aligned_simulations()
    by_scen = {s.scenario: s for s in sims}

    s_sqrt = by_scen["cached_sqrt_ignored_if_state_overrides"]
    assert s_sqrt.state_complete_declared is True
    assert s_sqrt.best_quote_is_none is False
    assert s_sqrt.gross_raw == "5"


def test_bool_flags_tokens_gross_raw_unit_guard(input_files):
    # Verify that in T025 decisions, token addresses are formatted strings, zero_for_one are booleans
    decisions_path = input_files["T025_run4_tri_decisions.jsonl"]
    metrics = run_decisions_census(decisions_path)

    # There should be exactly 1 gross-positive record
    assert len(metrics.gross_positive_records) == 1
    pos_rec = metrics.gross_positive_records[0]
    assert pos_rec["gross_raw"] == "2353606921708"
    assert pos_rec["state_complete"] is True
    assert isinstance(pos_rec["cycle"]["zero_for_one"], list)
    assert len(pos_rec["cycle"]["zero_for_one"]) == 3
    assert all(isinstance(b, bool) for b in pos_rec["cycle"]["zero_for_one"])
    assert len(pos_rec["cycle"]["tokens"]) == 4
    assert all(t.startswith("0x") and len(t) == 42 for t in pos_rec["cycle"]["tokens"])


def test_actual_records_count_conservation(input_files):
    decisions_path = input_files["T025_run4_tri_decisions.jsonl"]
    m = run_decisions_census(decisions_path)

    # 1. Total conservation
    assert m.total_records == 56354
    assert m.state_complete_false == 55210
    assert m.state_complete_true == 1144
    assert m.total_records == m.state_complete_false + m.state_complete_true

    # 2. Complete records leg outputs conservation
    assert m.complete_legs_out_all_zero == 16
    assert m.complete_legs_out_all_nonzero == 1128
    assert m.complete_legs_out_partial_zero == 0
    assert m.state_complete_true == m.complete_legs_out_all_zero + m.complete_legs_out_all_nonzero

    # 3. Complete records gross_raw conservation
    assert m.complete_gross_raw_minus_one == 1143
    assert m.complete_gross_raw_positive == 1
    assert m.complete_gross_raw_zero == 0
    assert m.complete_gross_raw_other_negative == 0
    assert m.state_complete_true == m.complete_gross_raw_minus_one + m.complete_gross_raw_positive

    # 4. Best_in conservation
    assert m.complete_best_in_zero == 0
    assert m.complete_best_in_nonzero == 1144

    # 5. Null quote and ambiguous counts
    assert m.complete_zero_leg_outputs_count == 16
    assert m.ambiguous_candidate_count == 1127


def test_degeneracy_reporting(input_files):
    decisions_path = input_files["T025_run4_tri_decisions.jsonl"]
    m = run_decisions_census(decisions_path)
    deg = evaluate_degeneracy(m)

    assert deg["gross_positive_degenerate"] is True
    assert deg["gross_positive_sample_size"] == 1
    assert deg["net_positive_degenerate"] is True
    assert deg["net_positive_sample_size"] == 0
    assert deg["overall_status"] == "DEGENERATE_EXTREME_SUBPOPULATION"


def test_output_artifacts_exist_and_valid():
    audit_file = DEFAULT_OUT_DIR / "QUOTE_FAILURES_AUDIT.json"
    summary_file = DEFAULT_OUT_DIR / "SUMMARY.json"

    assert audit_file.exists()
    assert summary_file.exists()

    import json
    sum_data = json.loads(summary_file.read_text(encoding="utf-8"))
    assert sum_data["metrics"]["total_records"] == 56354
    assert sum_data["metrics"]["state_complete_true"] == 1144
    assert sum_data["metrics"]["complete_legs_out_all_zero"] == 16
    assert sum_data["metrics"]["ambiguous_candidate_count"] == 1127
    assert sum_data["verdicts"]["shas_ok"] is True
    assert sum_data["verdicts"]["anchors_delta"] == 0
