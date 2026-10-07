#!/usr/bin/env python3
"""test_t034_bootstraprefs.py: Unit and regression tests for T034 Bootstrap Block Reference Audit.

Requirements tested:
1. Exact SHA256 verification and source mismatch detection.
2. Meaningful anchor mutation detection.
3. Missing body UNKNOWN recognition (external helpers outside pipeline.rs).
4. Numeric hex vs hash detection and mixed refs detection on injected fixtures.
5. Comments not treated as code semantic proof.
6. Transport retry and historical repin semantics.
7. Dynamic sentence assembly (verifying no hardcoded conclusion strings).
8. Degeneracy guard (sample size < 10 or zero denominators).
9. End-to-end execution.

Note: No unlink/rmtree/remove/rm/TemporaryDirectory cleanup; fixtures retained with mkdtemp under TMPDIR.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.chain_census.t034_bootstraprefs import (
    EXPECTED_PIPELINE_SHA,
    EXPECTED_T028_SHAS,
    SOURCE_ANCHORS,
    analyze_blockref_semantics,
    analyze_retry_and_repin_semantics,
    assemble_verdicts,
    build_call_ref_ledger,
    build_minimal_instrumentation_plan,
    compute_sha256,
    run_audit,
    verify_anchors,
    verify_source_files,
)

PIPELINE_FILE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T034_pipeline_source/pipeline.rs")
ENGINE_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source")
DEFAULT_OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T034_bootstraprefs")


def test_sha256_verification_and_mismatch() -> None:
    """Verifies that real pipeline.rs matches expected SHA and mismatch is caught."""
    assert PIPELINE_FILE.exists(), f"Missing input {PIPELINE_FILE}"
    actual_sha = compute_sha256(PIPELINE_FILE)
    assert actual_sha == EXPECTED_PIPELINE_SHA

    # Create mutated fixture in external TMPDIR without cleanup
    tmp_dir = Path(tempfile.mkdtemp(prefix="t034_test_sha_", dir=os.environ.get("TMPDIR", "/tmp")))
    mutated_file = tmp_dir / "pipeline.rs"
    content = PIPELINE_FILE.read_bytes() + b"\n// mutation"
    mutated_file.write_bytes(content)

    results, ok = verify_source_files(mutated_file, ENGINE_DIR)
    assert not ok
    assert not results["pipeline.rs"]["matched"]
    assert results["pipeline.rs"]["actual_sha"] != EXPECTED_PIPELINE_SHA


def test_meaningful_anchor_mutation() -> None:
    """Verifies that mutating an anchor snippet or line range fails anchor verification."""
    mutated_anchors = copy.deepcopy(SOURCE_ANCHORS)
    target = mutated_anchors[1]  # execute_bootstrap_block_ref_hex_format
    assert target["anchor_id"] == "execute_bootstrap_block_ref_hex_format"
    # Mutate snippet
    target["expected_snippet"] = "    let block_ref = format!(\"0x{:064x}\", block_hash);"

    res_list, matched_cnt, total_cnt = verify_anchors(PIPELINE_FILE, ENGINE_DIR, mutated_anchors)
    assert matched_cnt == total_cnt - 1
    mutated_res = [r for r in res_list if r["anchor_id"] == "execute_bootstrap_block_ref_hex_format"][0]
    assert not mutated_res["matched"]
    assert mutated_res["diff_len"] != 0


def test_missing_body_unknown() -> None:
    """Verifies that init_v3_window and init_v4_window bodies are marked UNKNOWN_OUTSIDE_FILE_HELPER."""
    pipeline_text = PIPELINE_FILE.read_text(encoding="utf-8")

    # The declarations `fn init_v3_window` and `fn init_v4_window` should NOT exist in pipeline.rs
    assert "fn init_v3_window" not in pipeline_text
    assert "fn init_v4_window" not in pipeline_text

    external_anchor = [a for a in SOURCE_ANCHORS if a["anchor_id"] == "window_init_helpers_outside_pipeline_file"][0]
    assert external_anchor["epistemic_status"] == "UNKNOWN_OUTSIDE_FILE_HELPER"
    assert "crate::window" in external_anchor["summary"]


def test_blockref_numeric_vs_hash_and_mixed_refs_detected() -> None:
    """Verifies detection of pure numeric hex refs and catches mixed refs on injected fixtures."""
    actual_analysis = analyze_blockref_semantics(PIPELINE_FILE)
    assert actual_analysis["status"] == "ANALYZED"
    assert not actual_analysis["is_degenerate"]
    assert actual_analysis["numeric_hex_count"] == 1
    assert actual_analysis["hash_count"] == 0

    # Injected fixture with mixed references (both numeric and hash)
    tmp_dir = Path(tempfile.mkdtemp(prefix="t034_test_mixed_", dir=os.environ.get("TMPDIR", "/tmp")))
    fixture_file = tmp_dir / "pipeline_mixed.rs"
    fixture_content = (
        'let block_ref = format!("0x{:x}", pinned);\n'
        'let block_ref = block_hash.clone();\n'
    )
    fixture_file.write_text(fixture_content, encoding="utf-8")

    mixed_analysis = analyze_blockref_semantics(fixture_file)
    assert mixed_analysis["numeric_hex_count"] == 1
    assert mixed_analysis["hash_count"] == 1
    assert mixed_analysis["total_constructions"] == 2


def test_comments_not_code_semantic_proof() -> None:
    """Ensures comments mentioning block_ref or block_hash are ignored in executable code counts."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="t034_test_comments_", dir=os.environ.get("TMPDIR", "/tmp")))
    fixture_file = tmp_dir / "pipeline_comments.rs"
    fixture_content = (
        '// let block_ref = format!("0x{:x}", pinned);\n'
        '/* block_ref = block_hash; */\n'
        '* block_ref and block_hash in doc\n'
        'let block_ref = format!("0x{:x}", pinned);\n'
    )
    fixture_file.write_text(fixture_content, encoding="utf-8")

    analysis = analyze_blockref_semantics(fixture_file)
    assert analysis["numeric_hex_count"] == 1
    assert analysis["hash_count"] == 0
    assert analysis["comment_mentions_count"] >= 2


def test_transport_retry_and_repin_semantics() -> None:
    """Verifies transport retry does not change ref and missing historical state does not cause repin."""
    live_rpc_path = ENGINE_DIR / "live_rpc.rs"
    semantics = analyze_retry_and_repin_semantics(live_rpc_path, PIPELINE_FILE)
    assert semantics["transport_retry_changes_block_ref"] is False
    assert semantics["missing_historical_state_causes_repin"] is False
    assert semantics["state_override_gate"] == "st.block_number <= pinned"
    assert semantics["binary_correspondence"] == "UNVERIFIED"
    assert semantics["queue_delay_measurement"] == "UNKNOWN"


def test_dynamic_sentence_assembly() -> None:
    """Verifies that conclusion sentences dynamically assemble and flip when variables change."""
    blockref_info = {"numeric_hex_count": 1, "hash_count": 0, "is_degenerate": False}
    semantics_false = {
        "transport_retry_changes_block_ref": False,
        "missing_historical_state_causes_repin": False,
        "state_override_gate": "st.block_number <= pinned",
        "window_insert_policy": "unconditional_for_initialized",
        "binary_correspondence": "UNVERIFIED",
        "queue_delay_measurement": "UNKNOWN",
    }
    verdict1 = assemble_verdicts(True, 17, 17, blockref_info, semantics_false)
    assert verdict1["overall_status"] == "PASS"
    assert "transport_retry_changes_block_ref=False" in verdict1["sentences"]["transport_retry"]
    assert "missing_historical_state_causes_repin=False" in verdict1["sentences"]["repin_behavior"]

    # Flip variables
    semantics_true = copy.deepcopy(semantics_false)
    semantics_true["transport_retry_changes_block_ref"] = True
    semantics_true["missing_historical_state_causes_repin"] = True
    verdict2 = assemble_verdicts(True, 17, 17, blockref_info, semantics_true)
    assert verdict2["overall_status"] == "FAIL"
    assert "transport_retry_changes_block_ref=True" in verdict2["sentences"]["transport_retry"]
    assert "missing_historical_state_causes_repin=True" in verdict2["sentences"]["repin_behavior"]


def test_degeneracy_guard() -> None:
    """Verifies that sample size n < 10 marks DEGENERATE and excludes sample from normal verdict."""
    blockref_info = {"numeric_hex_count": 1, "hash_count": 0, "is_degenerate": False}
    semantics = {
        "transport_retry_changes_block_ref": False,
        "missing_historical_state_causes_repin": False,
        "state_override_gate": "st.block_number <= pinned",
        "window_insert_policy": "unconditional_for_initialized",
        "binary_correspondence": "UNVERIFIED",
        "queue_delay_measurement": "UNKNOWN",
    }
    # n = 5 < 10
    verdict = assemble_verdicts(True, 5, 5, blockref_info, semantics)
    assert verdict["is_degenerate"] is True
    assert "DEGENERATE" in verdict["sentences"]["anchor_verification"]
    assert verdict["overall_status"] == "FAIL"


def test_end_to_end_audit_execution() -> None:
    """Runs run_audit and verifies output JSON files are created with valid schemas."""
    tmp_out = Path(tempfile.mkdtemp(prefix="t034_test_out_", dir=os.environ.get("TMPDIR", "/tmp")))
    res = run_audit(PIPELINE_FILE, ENGINE_DIR, tmp_out)

    assert res["verdict"]["overall_status"] == "PASS"
    assert (tmp_out / "t034_bootstraprefs_audit.json").exists()
    assert (tmp_out / "t034_bootstraprefs_summary.json").exists()

    ledger = build_call_ref_ledger()
    assert len(ledger) >= 5

    plan = build_minimal_instrumentation_plan()
    assert len(plan["telemetry_fields"]) >= 4
