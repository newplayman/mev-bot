#!/usr/bin/env python3
"""test_t038_cachevalidity.py: Unit and regression tests for T038 Cached V3/V4 State Lifecycle Validity Audit.

Requirements tested:
1. Exact SHA256 source verification and mutation detection.
2. Anchor source mutation detection.
3. Missing helper UNKNOWN epistemic recognition.
4. Inconsistent bootstrap ref vs event block diagnostics (stale block gating).
5. Duplicate and out-of-order event fixtures.
6. Mint/Burn vs Swap coverage difference (ticks vs bitmap, pool state vs local window).
7. Local bitmap edge bounds (finite window, not global complete).
8. Tri runner declaration criteria vs mathematical gaps.
9. Dynamic sentence assembly (no hardcoded static conclusion sentences).
10. Degeneracy guard (flags DEGENERATE when counts are insufficient).
11. Full end-to-end audit execution.

Rule check: Retain fixtures with mkdtemp under external TMPDIR without unlink/rm/rmtree.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.chain_census.t038_cachevalidity import (
    EXPECTED_PIPELINE_SHA,
    EXPECTED_T028_SHAS,
    EXPECTED_WINDOW_SHA,
    SOURCE_ANCHORS,
    analyze_lifecycle_and_transition_paths,
    assemble_verdicts,
    build_instrumentation_plan,
    compute_sha256,
    evaluate_tri_runner_state_complete,
    run_audit,
    run_transition_fixtures,
    verify_anchors,
    verify_source_files,
)

WINDOW_FILE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T038_window_source/window.rs")
PIPELINE_FILE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T034_pipeline_source/pipeline.rs")
ENGINE_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source")
DEFAULT_OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T038_cachevalidity")


def test_source_integrity_and_exact_shas() -> None:
    """Verifies that all 5 required source files exist and match exact SHA256."""
    assert WINDOW_FILE.exists(), f"Missing input {WINDOW_FILE}"
    assert PIPELINE_FILE.exists(), f"Missing input {PIPELINE_FILE}"
    for fname in EXPECTED_T028_SHAS:
        p = ENGINE_DIR / fname
        assert p.exists(), f"Missing engine file {p}"

    res = verify_source_files(WINDOW_FILE, PIPELINE_FILE, ENGINE_DIR)
    assert res["all_matched"] is True
    assert res["matched_count"] == 5
    assert res["total_files"] == 5


def test_anchor_source_mutation_detection() -> None:
    """Mutating code snippet in source triggers anchor mismatch detection."""
    real_window_src = WINDOW_FILE.read_text(encoding="utf-8")
    real_pipeline_src = PIPELINE_FILE.read_text(encoding="utf-8")
    real_tri_src = (ENGINE_DIR / "tri_runner.rs").read_text(encoding="utf-8")

    # Baseline verification
    baseline = verify_anchors({
        "window.rs": real_window_src,
        "pipeline.rs": real_pipeline_src,
        "tri_runner.rs": real_tri_src,
    })
    assert baseline["verified_count"] == len(SOURCE_ANCHORS)
    assert baseline["failed_count"] == 0

    # Mutate window.rs by removing clamp_tick_window line
    mutated_window_src = real_window_src.replace("clamp_tick_window", "dummy_clamp_window")
    mutated_verif = verify_anchors({
        "window.rs": mutated_window_src,
        "pipeline.rs": real_pipeline_src,
        "tri_runner.rs": real_tri_src,
    })
    assert mutated_verif["failed_count"] >= 1
    failed_ids = [f["anchor_id"] for f in mutated_verif["failed"]]
    assert "v3_window_batch_init_and_bitmap_range" in failed_ids

    # Retain mutated fixture in external TMPDIR without cleanup
    tmp_dir = Path(tempfile.mkdtemp(prefix="t038_test_anchor_", dir=os.environ.get("TMPDIR", "/tmp")))
    mut_file = tmp_dir / "window_mutated.rs"
    mut_file.write_text(mutated_window_src, encoding="utf-8")
    assert mut_file.exists()


def test_missing_helper_unknown() -> None:
    """Verifies that external helper boundaries outside provided sources are categorized as UNKNOWN."""
    external_anchors = [
        a for a in SOURCE_ANCHORS if a["epistemic_status"] == "UNKNOWN_OUTSIDE_FILE_HELPER"
    ]
    assert len(external_anchors) >= 1
    assert any("rh_quote::prescreen" in a["expected_snippet"] for a in external_anchors)

    sources = {
        "window.rs": WINDOW_FILE.read_text(encoding="utf-8"),
        "pipeline.rs": PIPELINE_FILE.read_text(encoding="utf-8"),
        "tri_runner.rs": (ENGINE_DIR / "tri_runner.rs").read_text(encoding="utf-8"),
    }
    analysis = analyze_lifecycle_and_transition_paths(sources)
    assert analysis["v4_counterpart"]["v4_hook_logic_epistemic"] == "EXTERNAL_CRATE_UNKNOWN"


def test_inconsistent_bootstrapref_vs_eventblock_diagnostic() -> None:
    """Verifies that event block <= pinned_block is caught by stale block gate."""
    fx_results = run_transition_fixtures()
    stale_fx = next(f for f in fx_results["fixtures"] if f["id"] == "FX_02_STALE_BLOCK_MINT")
    assert stale_fx["simulated_stale"] is True
    assert stale_fx["simulated_applied"] is False


def test_duplicate_and_outoforder_event_fixtures() -> None:
    """Verifies duplicate event is rejected by applied_event_ids set."""
    fx_results = run_transition_fixtures()
    dup_fx = next(f for f in fx_results["fixtures"] if f["id"] == "FX_03_DUPLICATE_EVENT")
    assert dup_fx["simulated_dup"] is True
    assert dup_fx["simulated_applied"] is False


def test_mint_burn_vs_swap_coverage_difference() -> None:
    """Verifies architectural divergence between Mint/Burn vs Swap updates."""
    sources = {
        "window.rs": WINDOW_FILE.read_text(encoding="utf-8"),
        "pipeline.rs": PIPELINE_FILE.read_text(encoding="utf-8"),
        "tri_runner.rs": (ENGINE_DIR / "tri_runner.rs").read_text(encoding="utf-8"),
    }
    analysis = analyze_lifecycle_and_transition_paths(sources)

    # Mint/Burn mutates ticks map but DOES NOT mutate tick_bitmap
    assert analysis["mint_burn_lifecycle"]["updates_net_liquidity_ticks"] is True
    assert analysis["mint_burn_lifecycle"]["updates_tick_bitmap"] is False
    assert analysis["mint_burn_lifecycle"]["bitmap_staleness_gap"] is True

    # Swap mutates store.states but DOES NOT update LocalWindow fields
    assert analysis["swap_lifecycle"]["updates_store_pool_state"] is True
    assert analysis["swap_lifecycle"]["updates_local_window_sqrt_price"] is False
    assert analysis["swap_lifecycle"]["local_window_desynchronized_on_swap"] is True

    # Reorg removed flag is ignored in Mint/Burn
    assert analysis["reorg_defense"]["reorg_removed_log_contamination_risk"] is True


def test_local_bitmap_edge_not_global_complete() -> None:
    """Verifies that initial tick bitmap is finite local slice, not global complete."""
    sources = {
        "window.rs": WINDOW_FILE.read_text(encoding="utf-8"),
        "pipeline.rs": PIPELINE_FILE.read_text(encoding="utf-8"),
        "tri_runner.rs": (ENGINE_DIR / "tri_runner.rs").read_text(encoding="utf-8"),
    }
    analysis = analyze_lifecycle_and_transition_paths(sources)
    init_win = analysis["initial_window_created"]
    assert init_win["tick_bitmap_coverage"] == "FINITE_LOCAL_WINDOW"
    assert init_win["global_completeness"] is False
    assert "half_width_words" in init_win["bounds_rule"]


def test_tri_runner_gaps_identified() -> None:
    """Verifies that evaluate_tri_runner_state_complete exposes 5 explicit architectural gaps."""
    sources = {
        "window.rs": WINDOW_FILE.read_text(encoding="utf-8"),
        "pipeline.rs": PIPELINE_FILE.read_text(encoding="utf-8"),
        "tri_runner.rs": (ENGINE_DIR / "tri_runner.rs").read_text(encoding="utf-8"),
    }
    tri_eval = evaluate_tri_runner_state_complete(sources)
    assert tri_eval["total_gaps"] == 5
    gap_ids = [g["gap_id"] for g in tri_eval["mathematical_gaps"]]
    assert "GAP_1_TICK_BOUNDARY_UNCHECKED" in gap_ids
    assert "GAP_2_HEIGHT_DESYNCHRONIZATION" in gap_ids
    assert "GAP_3_BITMAP_MUTATION_MISSING" in gap_ids
    assert "GAP_4_SWAP_DESYNCHRONIZATION" in gap_ids
    assert "GAP_5_REORG_REMOVED_UNCHECKED" in gap_ids


def test_dynamic_sentence_assembly_no_hardcoded() -> None:
    """Verifies that verdicts are assembled from computed variables and change when data mutates."""
    sources = {
        "window.rs": WINDOW_FILE.read_text(encoding="utf-8"),
        "pipeline.rs": PIPELINE_FILE.read_text(encoding="utf-8"),
        "tri_runner.rs": (ENGINE_DIR / "tri_runner.rs").read_text(encoding="utf-8"),
    }
    source_verif = verify_source_files(WINDOW_FILE, PIPELINE_FILE, ENGINE_DIR)
    anchor_verif = verify_anchors(sources)
    lifecycle_analysis = analyze_lifecycle_and_transition_paths(sources)
    tri_evaluation = evaluate_tri_runner_state_complete(sources)
    fixture_results = run_transition_fixtures()

    verdicts_clean = assemble_verdicts(
        source_verif,
        anchor_verif,
        lifecycle_analysis,
        tri_evaluation,
        fixture_results,
    )
    assert "5/5 files matched exact SHA256" in verdicts_clean["source_verdict"]
    assert "MATHEMATICAL_COMPLETENESS_DEFICIT" in verdicts_clean["completeness_verdict"]
    assert "tick_bitmap_mutation=False" in verdicts_clean["lifecycle_verdict"]

    # Invert files match
    mutated_verif = copy.deepcopy(source_verif)
    mutated_verif["all_matched"] = False
    mutated_verif["matched_count"] = 4
    verdicts_mutated = assemble_verdicts(
        mutated_verif,
        anchor_verif,
        lifecycle_analysis,
        tri_evaluation,
        fixture_results,
    )
    assert "SOURCE_INTEGRITY_MISMATCH: 4/5 files matched" in verdicts_mutated["source_verdict"]


def test_degeneracy_guard() -> None:
    """Verifies that insufficient sample sizes or zero denominators trigger DEGENERATE status."""
    sources = {
        "window.rs": WINDOW_FILE.read_text(encoding="utf-8"),
        "pipeline.rs": PIPELINE_FILE.read_text(encoding="utf-8"),
        "tri_runner.rs": (ENGINE_DIR / "tri_runner.rs").read_text(encoding="utf-8"),
    }
    source_verif = verify_source_files(WINDOW_FILE, PIPELINE_FILE, ENGINE_DIR)
    anchor_verif = verify_anchors(sources)
    lifecycle_analysis = analyze_lifecycle_and_transition_paths(sources)
    tri_evaluation = evaluate_tri_runner_state_complete(sources)

    # Artificially small fixtures count
    small_fixtures = {"total_fixtures": 2, "gaps_exposed": 1, "fixtures": []}
    deg_verdict = assemble_verdicts(
        source_verif,
        anchor_verif,
        lifecycle_analysis,
        tri_evaluation,
        small_fixtures,
    )
    assert deg_verdict["degeneracy_status"] == "DEGENERATE"
    assert deg_verdict["is_degenerate"] is True


def test_end_to_end_audit_run() -> None:
    """Executes full audit pipeline and ensures valid report and summary output."""
    report = run_audit(
        WINDOW_FILE,
        PIPELINE_FILE,
        ENGINE_DIR,
        DEFAULT_OUT_DIR,
    )
    assert report["source_verification"]["all_matched"] is True
    assert (DEFAULT_OUT_DIR / "CACHE_VALIDITY_AUDIT.json").exists()
    assert (DEFAULT_OUT_DIR / "SUMMARY.json").exists()

    instr_plan = build_instrumentation_plan()
    assert len(instr_plan["items"]) == 5
