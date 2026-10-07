#!/usr/bin/env python3
"""test_t038_cachevalidity.py: Unit and regression tests for T038 Cached V3/V4 State Lifecycle Validity Audit.

Requirements tested:
1. Exact SHA256 source verification and mutation detection.
2. Anchor source mutation detection.
3. Missing helper UNKNOWN epistemic recognition.
4. Inconsistent bootstrap ref vs event block diagnostics (stale block gating).
5. Duplicate and out-of-order event fixtures.
6. netzero != grosszero: net 0 tick can remain initialized when liquidity_gross > 0; gross 0 is excluded.
7. sourcewithoutbitmapfieldcannotassertstalebitmapconsumer: LocalTickWindow has no persistent tick_bitmap member.
8. consumerfieldunknown: tri_runner passes both store.states and cycle_windows to best_size_with_deadline.
9. suppliedsourcescannotclaimsystemnoguards: source code contains active guards (stale block, dedup, install override).
10. Local bitmap edge bounds: finite window bounded by half_width_words, not global complete.
11. Dynamic sentence assembly: no hardcoded static conclusion sentences.
12. Degeneracy guard: flags DEGENERATE when counts are insufficient.
13. Full end-to-end audit execution.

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
    stale_fx = next(f for f in fx_results["fixtures"] if f["id"] == "FX_01_STALE_BLOCK_REJECTION")
    assert stale_fx["simulated_applied"] is False
    assert stale_fx["guard_fired"] is True
    assert stale_fx["actual_outcome"] == "SKIPPED_AS_STALE"


def test_duplicate_and_outoforder_event_fixtures() -> None:
    """Verifies duplicate event is rejected by applied_event_ids set."""
    fx_results = run_transition_fixtures()
    dup_fx = next(f for f in fx_results["fixtures"] if f["id"] == "FX_02_DUPLICATE_EVENT_DEDUP")
    assert dup_fx["simulated_applied"] is False
    assert dup_fx["guard_fired"] is True
    assert dup_fx["actual_outcome"] == "SKIPPED_AS_DUPLICATE"


def test_netzero_not_grosszero() -> None:
    """Verifies that liquidity_gross > 0 with liquidity_net == 0 is validly initialized, while gross == 0 is phantom."""
    sources = {
        "window.rs": WINDOW_FILE.read_text(encoding="utf-8"),
        "pipeline.rs": PIPELINE_FILE.read_text(encoding="utf-8"),
        "tri_runner.rs": (ENGINE_DIR / "tri_runner.rs").read_text(encoding="utf-8"),
    }
    analysis = analyze_lifecycle_and_transition_paths(sources)
    init_info = analysis["initial_window_created"]
    assert init_info["gross_zero_phantom_gate"] is True
    assert init_info["net_zero_permitted_if_gross_positive"] is True

    # Check fixture results
    fx_results = run_transition_fixtures()
    net_zero_fx = next(f for f in fx_results["fixtures"] if f["id"] == "FX_03_NET_ZERO_VS_GROSS_ZERO")
    assert net_zero_fx["actual_outcome"] == "INITIALIZED_VALID"
    assert net_zero_fx["retained_in_ticks"] is True

    gross_zero_fx = next(f for f in fx_results["fixtures"] if f["id"] == "FX_04_GROSS_ZERO_PHANTOM")
    assert gross_zero_fx["actual_outcome"] == "PHANTOM_EXCLUDED"
    assert gross_zero_fx["retained_in_ticks"] is False


def test_source_without_bitmap_field_cannot_assert_stale_bitmap_consumer() -> None:
    """LocalTickWindow has no persistent tick_bitmap member; cannot assert stale bitmap traversal from missing member."""
    sources = {
        "window.rs": WINDOW_FILE.read_text(encoding="utf-8"),
        "pipeline.rs": PIPELINE_FILE.read_text(encoding="utf-8"),
        "tri_runner.rs": (ENGINE_DIR / "tri_runner.rs").read_text(encoding="utf-8"),
    }
    analysis = analyze_lifecycle_and_transition_paths(sources)
    assert analysis["initial_window_created"]["local_tick_window_has_persistent_bitmap"] is False

    eval_res = evaluate_tri_runner_state_complete(sources)
    bitmap_qual = next(q for q in eval_res["epistemic_qualifications"] if q["subject"] == "TICK_BITMAP_CONSUMER")
    assert "no persistent tick_bitmap member" in bitmap_qual["local_fact"]
    assert "UNKNOWN_EXTERNAL_CONSUMER" in bitmap_qual["downstream_consumer_status"]


def test_consumer_field_unknown() -> None:
    """tri_runner passes BOTH store.states and cycle_windows to best_size_with_deadline; consumer field read is UNKNOWN."""
    sources = {
        "window.rs": WINDOW_FILE.read_text(encoding="utf-8"),
        "pipeline.rs": PIPELINE_FILE.read_text(encoding="utf-8"),
        "tri_runner.rs": (ENGINE_DIR / "tri_runner.rs").read_text(encoding="utf-8"),
    }
    analysis = analyze_lifecycle_and_transition_paths(sources)
    coupling = analysis["quote_consumer_coupling"]
    assert coupling["passes_store_states"] is True
    assert coupling["passes_cycle_windows"] is True
    assert coupling["consumer_body_available"] is False
    assert coupling["consumer_field_read_epistemic"] == "UNKNOWN_EXTERNAL_CONSUMER"


def test_supplied_sources_cannot_claim_system_no_guards() -> None:
    """Supplied sources contain active concrete guards (stale_block, dedup, install_override), refuting 'no guards' claim."""
    sources = {
        "window.rs": WINDOW_FILE.read_text(encoding="utf-8"),
        "pipeline.rs": PIPELINE_FILE.read_text(encoding="utf-8"),
        "tri_runner.rs": (ENGINE_DIR / "tri_runner.rs").read_text(encoding="utf-8"),
    }
    analysis = analyze_lifecycle_and_transition_paths(sources)
    guards = analysis["active_mechanical_guards"]
    assert guards["stale_block_filter"] == "ACTIVE_GUARD_SKIP_LEQ_PINNED"
    assert guards["event_deduplication"] == "ACTIVE_GUARD_SET_DEDUP"
    assert guards["install_override_gate"] == "ACTIVE_GUARD_PREVENT_BACKWARD_OVERRIDE"
    assert guards["max_event_ids_tracked"] == 4096
    assert guards["prune_horizon_blocks"] == 64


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


def test_dynamic_sentence_assembly_no_hardcoded() -> None:
    """Verifies that verdicts are assembled dynamically from variables and reflect mutations."""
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
    assert "local_tick_window_has_persistent_bitmap=False" in verdicts_clean["qualification_verdict"]
    assert "UNKNOWN" in verdicts_clean["qualification_verdict"]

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

    small_fixtures = {"total_fixtures": 2, "guards_verified": 2, "fixtures": []}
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
