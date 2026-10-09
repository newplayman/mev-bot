#!/usr/bin/env python3
"""
tools/chain_census/test_t008_forwardadmission.py
================================================
Unit tests for T008 Forward Admission Offline Diagnostics.

Verifies:
1. Quote token priority rule: USDG (P0) > USDC (P1) > WETH (P2).
2. Git 9c source code anchors, file hashes, and line anchors.
3. 5 Rejection checkpoints across all 6 candidate packets:
   - hooks exclusion (nonzero vs zero)
   - dynamic v4 fee flag (0x800000)
   - v2 factory fee table lookup (factory 0x8bceaa40 verified 30 bps)
   - token alias pair index (1 pair, 1 combo)
   - tax status rawOK vs orderKNOWN finite zero
4. Observer gap identification (pipeline pre-order drop vs OrderFlow diag emission).
5. Degeneracy detection (sample n < 5 and zero candidates).
6. Dynamic verdict assembly (Rule 1 compliance: flips with data, no hardcoded verdict strings).
"""

import json
from pathlib import Path
import pytest

from tools.chain_census.t008_forwardadmission import (
    determine_quote_and_base_tokens,
    derive_source_anchors_manifest,
    analyze_candidate_admission,
    run_forward_admission_diagnostics,
    assemble_verdict_summary,
    WETH_ADDRESS,
    USDG_ADDRESS,
    USDC_ADDRESS,
    V4_DYNAMIC_FEE_FLAG,
    TARGET_COMMIT_SHA,
)

REPO_ROOT = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-forwardadmission")
ARTIFACTS_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
PRIMARY_KEYS_PATH = ARTIFACTS_DIR / "T008_offline_sparsepairtaxkeys" / "primary_independent_exact_candidate_keys.json"
CANDIDATE_PACKETS_PATH = ARTIFACTS_DIR / "T008_offline_sparsepairtaxkeys" / "candidate_tax_key_packets.json"
DOSSIERS_DIR = ARTIFACTS_DIR / "T008_offline_sparsepairdossiers"
FROZEN_TAX_CACHE_PATH = ARTIFACTS_DIR / "T007b_shadowinputs" / "tax_cache.json"


def test_quote_and_base_token_priority_order():
    tok_other = "0x1234567890123456789012345678901234567890"

    # WETH + other -> WETH quote
    q, b, rule = determine_quote_and_base_tokens([tok_other, WETH_ADDRESS])
    assert q == WETH_ADDRESS.lower()
    assert b == tok_other.lower()
    assert rule == "PRIORITY_WETH_P2"

    # USDG + other -> USDG quote (Priority 0)
    q, b, rule = determine_quote_and_base_tokens([USDG_ADDRESS, tok_other])
    assert q == USDG_ADDRESS.lower()
    assert b == tok_other.lower()
    assert rule == "PRIORITY_USDG_P0"

    # USDC + other -> USDC quote (Priority 1)
    q, b, rule = determine_quote_and_base_tokens([tok_other, USDC_ADDRESS])
    assert q == USDC_ADDRESS.lower()
    assert b == tok_other.lower()
    assert rule == "PRIORITY_USDC_P1"

    # Precedence: USDG beats USDC
    q, b, rule = determine_quote_and_base_tokens([USDC_ADDRESS, USDG_ADDRESS])
    assert q == USDG_ADDRESS.lower()
    assert b == USDC_ADDRESS.lower()
    assert rule == "PRIORITY_USDG_P0"

    # Precedence: USDC beats WETH
    q, b, rule = determine_quote_and_base_tokens([WETH_ADDRESS, USDC_ADDRESS])
    assert q == USDC_ADDRESS.lower()
    assert b == WETH_ADDRESS.lower()
    assert rule == "PRIORITY_USDC_P1"


def test_git_source_anchors_manifest():
    manifest = derive_source_anchors_manifest(REPO_ROOT, TARGET_COMMIT_SHA)
    assert manifest["commit_sha"] == TARGET_COMMIT_SHA
    assert manifest["files_count"] >= 15

    # Check key files exist and have non-empty bytes
    key_files = [
        "rh_engine/src/main.rs",
        "rh_engine/src/runner.rs",
        "rh_engine/src/order_adapter.rs",
        "rh_engine/src/diag_writer.rs",
        "rh_replay/src/pipeline.rs",
        "rh_plan/src/plan.rs",
        "rh_plan/src/tax.rs",
        "rh_plan/src/types.rs",
        "rh_quote/src/leg_quote.rs",
        "config/v2_fee_table.toml",
    ]
    for kf in key_files:
        assert kf in manifest["files"], f"Missing {kf}"
        f_info = manifest["files"][kf]
        assert f_info["exists"] is True
        assert f_info["bytes"] > 0
        assert len(f_info["sha256"]) == 64
        assert len(f_info["anchors"]) > 0


def test_candidate_admission_diagnostics_execution():
    results = run_forward_admission_diagnostics(
        repo_path=REPO_ROOT,
        commit_sha=TARGET_COMMIT_SHA,
        candidate_packets_path=CANDIDATE_PACKETS_PATH,
        primary_keys_path=PRIMARY_KEYS_PATH,
        dossiers_dir=DOSSIERS_DIR,
        frozen_tax_cache_path=FROZEN_TAX_CACHE_PATH,
    )

    assert results["author"] == "worker"
    assert results["degeneracy"]["is_degenerate"] is False
    assert results["metrics"]["total_candidates"] == 6

    # 3 Hooked V4 vs 3 Zero hooks
    assert results["metrics"]["hook_distribution"]["NONZERO_HOOKS"] == 3
    assert results["metrics"]["hook_distribution"]["ZERO_HOOKS"] == 3

    # Tax Snapshot: 3 missing, 1 nonzero deficit, 2 clear
    assert results["metrics"]["tax_status_distribution"]["MISSING_KEYS"] == 3
    assert results["metrics"]["tax_status_distribution"]["NONZERO_DEFICIT"] == 1
    assert results["metrics"]["tax_status_distribution"]["ALL_KEYS_PRESENT_ZERO"] == 2

    # Snapshot keys: 11 unique, 6 present, 5 missing
    assert results["metrics"]["snapshot_keys_coverage"]["total_unique_keys"] == 11
    assert results["metrics"]["snapshot_keys_coverage"]["keys_present"] == 6
    assert results["metrics"]["snapshot_keys_coverage"]["keys_missing"] == 5


def test_candidate_specific_checkpoints():
    results = run_forward_admission_diagnostics(
        repo_path=REPO_ROOT,
        commit_sha=TARGET_COMMIT_SHA,
        candidate_packets_path=CANDIDATE_PACKETS_PATH,
        primary_keys_path=PRIMARY_KEYS_PATH,
        dossiers_dir=DOSSIERS_DIR,
        frozen_tax_cache_path=FROZEN_TAX_CACHE_PATH,
    )
    cands_by_id = {c["candidate_index"]: c for c in results["candidates"]}

    # C1: Hooked V4 (0x4e34...) + dynamic fee (0x800000) + missing tax keys
    c1 = cands_by_id[1]
    assert c1["checkpoints"]["hooks_exclusion"]["has_nonzero_hooks"] is True
    assert "0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544" in c1["checkpoints"]["hooks_exclusion"]["hooks"]
    assert c1["checkpoints"]["dynamic_v4_fee"]["dynamic_flag_detected"] is True
    assert c1["checkpoints"]["tax_cache_status"]["all_keys_present"] is False
    assert c1["primary_failure_point"]["planner_reject_code"] == "PlanPoolTypeHookedV4"

    # C2: V3 + V2. No hooks, V2 fee verified 30bps, snapshot keys present, but NONZERO deficit (100.0)
    c2 = cands_by_id[2]
    assert c2["checkpoints"]["hooks_exclusion"]["has_nonzero_hooks"] is False
    v2_res = c2["checkpoints"]["v2_factory_fee"]["resolutions"][0]
    assert v2_res["table_present"] is True
    assert v2_res["verified"] is True
    assert v2_res["fee_bps"] == 30.0
    assert c2["checkpoints"]["tax_cache_status"]["all_keys_present"] is True
    assert c2["checkpoints"]["tax_cache_status"]["any_nonzero_tax"] is True
    assert c2["primary_failure_point"]["planner_reject_code"] == "PlanTaxNonzero"
    assert c2["primary_failure_point"]["planner_code_id"] == 20

    # C3: V3 + V4 (hooked 0xe5e7...). Missing 1 tax key.
    c3 = cands_by_id[3]
    assert c3["checkpoints"]["hooks_exclusion"]["has_nonzero_hooks"] is True
    assert "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044" in c3["checkpoints"]["hooks_exclusion"]["hooks"]
    assert c3["checkpoints"]["tax_cache_status"]["all_keys_present"] is False
    assert c3["primary_failure_point"]["planner_reject_code"] == "PlanPoolTypeHookedV4"

    # C4: V3 + V3 (Ramses). No hooks, both tax keys present and 0.0 deficit.
    c4 = cands_by_id[4]
    assert c4["checkpoints"]["hooks_exclusion"]["has_nonzero_hooks"] is False
    assert c4["checkpoints"]["tax_cache_status"]["all_keys_present"] is True
    assert c4["checkpoints"]["tax_cache_status"]["any_nonzero_tax"] is False
    assert c4["primary_failure_point"] is None  # Passes offline static gates!

    # C5: V4 (hooked 0xd2f7...) + V3. Missing tax keys.
    c5 = cands_by_id[5]
    assert c5["checkpoints"]["hooks_exclusion"]["has_nonzero_hooks"] is True
    assert "0xd2f759a1cf13c30127c551c3aee04629aea200c0" in c5["checkpoints"]["hooks_exclusion"]["hooks"]
    assert c5["checkpoints"]["tax_cache_status"]["all_keys_present"] is False
    assert c5["primary_failure_point"]["planner_reject_code"] == "PlanPoolTypeHookedV4"

    # C6: V4 + V4 (both ZERO hooks, shared Manager key). Tax keys present and 0.0 deficit.
    c6 = cands_by_id[6]
    assert c6["checkpoints"]["hooks_exclusion"]["has_nonzero_hooks"] is False
    assert c6["checkpoints"]["tax_cache_status"]["all_keys_present"] is True
    assert c6["checkpoints"]["tax_cache_status"]["any_nonzero_tax"] is False
    assert c6["primary_failure_point"] is None  # Passes offline static gates!


def test_observer_gap_identification():
    results = run_forward_admission_diagnostics(
        repo_path=REPO_ROOT,
        commit_sha=TARGET_COMMIT_SHA,
        candidate_packets_path=CANDIDATE_PACKETS_PATH,
        primary_keys_path=PRIMARY_KEYS_PATH,
        dossiers_dir=DOSSIERS_DIR,
        frozen_tax_cache_path=FROZEN_TAX_CACHE_PATH,
    )
    cands_by_id = {c["candidate_index"]: c for c in results["candidates"]}

    # C1, C3, C5 have nonzero hooks / dynamic fee, so they get dropped in pipeline before OrderFlow
    for idx in [1, 3, 5]:
        assert cands_by_id[idx]["observer_gap"]["is_preorder_drop"] is True
        assert "no EngineDiagRecord" in cands_by_id[idx]["observer_gap"]["detail"]

    # C2, C4, C6 do not have hook drops
    for idx in [2, 4, 6]:
        assert cands_by_id[idx]["observer_gap"]["is_preorder_drop"] is False


def test_degeneracy_reporting():
    # 0 candidates triggers DEGENERATE_ZERO_CANDIDATES
    verdict_empty = assemble_verdict_summary(0, 0, {}, {}, {})
    assert verdict_empty == "DEGENERATE_ZERO_CANDIDATES"

    # Candidates with n < 5 trigger DEGENERATE_SAMPLE_DETECTED
    verdict_degen = assemble_verdict_summary(
        total_candidates=6,
        degenerate_count=2,
        tax_status_dist={"MISSING_KEYS": 1, "NONZERO_DEFICIT": 1, "ALL_KEYS_PRESENT_ZERO": 4},
        hook_dist={"NONZERO_HOOKS": 1, "ZERO_HOOKS": 5},
        rejection_dist={"PlanTaxNonzero": 1}
    )
    assert "DEGENERATE_SAMPLE_DETECTED(n_bad=2/6)" in verdict_degen


def test_dynamic_verdict_assembly_flips():
    # Test that changing numbers flips the output string dynamically (Rule 1 compliance)
    v1 = assemble_verdict_summary(
        total_candidates=6,
        degenerate_count=0,
        tax_status_dist={"MISSING_KEYS": 3, "NONZERO_DEFICIT": 1, "ALL_KEYS_PRESENT_ZERO": 2},
        hook_dist={"NONZERO_HOOKS": 3, "ZERO_HOOKS": 3},
        rejection_dist={"PlanPoolTypeHookedV4": 3, "PlanTaxNonzero": 1, "PASS_STATIC_GATES": 2}
    )
    v2 = assemble_verdict_summary(
        total_candidates=6,
        degenerate_count=0,
        tax_status_dist={"MISSING_KEYS": 0, "NONZERO_DEFICIT": 0, "ALL_KEYS_PRESENT_ZERO": 6},
        hook_dist={"NONZERO_HOOKS": 0, "ZERO_HOOKS": 6},
        rejection_dist={"PASS_STATIC_GATES": 6}
    )
    assert v1 != v2
    assert "HOOKS(nonzero=3, zero=3)" in v1
    assert "HOOKS(nonzero=0, zero=6)" in v2
    assert "TAX_SNAPSHOT(missing=3, nonzero=1, clear=2)" in v1
    assert "TAX_SNAPSHOT(missing=0, nonzero=0, clear=6)" in v2
