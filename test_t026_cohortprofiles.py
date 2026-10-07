#!/usr/bin/env python3
"""
test_t026_cohortprofiles.py

Comprehensive test suite for T026 Cohort Profiles.
Covers:
  - selection window filtering
  - duplicates deduping
  - missing receipts handling
  - outside-target unknown frequency assertion (not zero)
  - shared public router multiple EOAs assertion (never single bot)
  - mixed tokens and unconvertible cash valuation assertion
  - changed counts and dynamic assembled verdict reversibility (no hardcoded sentences)
  - real foreground inputs end-to-end integration

Rules adherence:
  - NO deletion of ANY files (no unlink, no rmtree, no remove, retain mkdtemp fixtures).
  - Primary foreground execution only.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
import pytest

from tools.chain_census.t026_cohortprofiles import (
    PUBLIC_ROUTER_ADDRESS,
    SMALL_SAMPLE_THRESHOLD,
    SWAP_TOPICS,
    compute_file_sha256,
    is_in_common_segments,
    load_and_validate_pairs,
    load_boundaries,
    load_receipts,
    run_cohort_profiling,
)

REAL_ARTIFACT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary")
REAL_BOUNDARIES_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-logs/segmented-window-boundaries.json")


def make_retained_tmpdir() -> Path:
    """Create a temporary directory under external TMPDIR that will NOT be cleaned up."""
    base_tmp = os.environ.get("TMPDIR", "/tmp")
    tmp = tempfile.mkdtemp(prefix="t026_test_fixture_", dir=base_tmp)
    return Path(tmp)


def test_selection_window_and_boundaries():
    boundaries = [
        {"ready_mono_ns": 1000, "common_observed_end_mono_ns": 2000},
        {"ready_mono_ns": 5000, "common_observed_end_mono_ns": 6000},
    ]
    # In window
    assert is_in_common_segments(1500, boundaries) is True
    assert is_in_common_segments(5500, boundaries) is True
    # Boundary edge
    assert is_in_common_segments(1000, boundaries) is True
    assert is_in_common_segments(2000, boundaries) is True
    # Out of window
    assert is_in_common_segments(500, boundaries) is False
    assert is_in_common_segments(2001, boundaries) is False
    assert is_in_common_segments(3000, boundaries) is False
    # None or non-int
    assert is_in_common_segments(None, boundaries) is False
    assert is_in_common_segments("1500", boundaries) is False


def test_pairs_filtering_scope_mode_overlap_and_duplicates():
    tmp_dir = make_retained_tmpdir()
    pairs_file = tmp_dir / "pairs.jsonl"
    boundaries = [{"ready_mono_ns": 100, "common_observed_end_mono_ns": 200}]

    records = [
        # Valid record 1
        {
            "block": 1000,
            "trigger_hash": "0xaaa",
            "candidate_hash": "0xbbb",
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "trigger_feed": {"mono_ns": 150},
            "candidate_feed": {"mono_ns": 160},
        },
        # Duplicate of record 1
        {
            "block": 1000,
            "trigger_hash": "0xaaa",
            "candidate_hash": "0xbbb",
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "trigger_feed": {"mono_ns": 150},
            "candidate_feed": {"mono_ns": 160},
        },
        # Rejected: scope
        {
            "block": 1001,
            "trigger_hash": "0xccc",
            "candidate_hash": "0xddd",
            "scope": "partial",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "trigger_feed": {"mono_ns": 150},
            "candidate_feed": {"mono_ns": 160},
        },
        # Rejected: overlap_required False
        {
            "block": 1002,
            "trigger_hash": "0xeee",
            "candidate_hash": "0xfff",
            "scope": "full_whitelist",
            "overlap_required": False,
            "mode": "immediate_next_transaction",
            "trigger_feed": {"mono_ns": 150},
            "candidate_feed": {"mono_ns": 160},
        },
        # Rejected: mode
        {
            "block": 1003,
            "trigger_hash": "0x111",
            "candidate_hash": "0x222",
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "next_block",
            "trigger_feed": {"mono_ns": 150},
            "candidate_feed": {"mono_ns": 160},
        },
        # Rejected: out of window mono_ns
        {
            "block": 1004,
            "trigger_hash": "0x333",
            "candidate_hash": "0x444",
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "trigger_feed": {"mono_ns": 50},
            "candidate_feed": {"mono_ns": 160},
        },
        # Valid record 2
        {
            "block": 1005,
            "trigger_hash": "0x555",
            "candidate_hash": "0x666",
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "trigger_feed": {"mono_ns": 120},
            "candidate_feed": {"mono_ns": 130},
        },
    ]

    with open(pairs_file, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")

    res = load_and_validate_pairs(pairs_file, boundaries)
    rec = res["reconciliation"]
    assert rec["total_raw"] == 7
    assert rec["scope_rejected"] == 1
    assert rec["overlap_rejected"] == 1
    assert rec["mode_rejected"] == 1
    assert rec["window_rejected"] == 1
    assert rec["duplicate_rejected"] == 1
    assert rec["accepted_count"] == 2
    assert rec["reconciled"] is False
    assert rec["delta"] == 2 - 821
    assert len(res["accepted_pairs"]) == 2


def test_missing_receipts_handling():
    tmp_dir = make_retained_tmpdir()
    pairs_file = tmp_dir / "pairs.jsonl"
    receipts_file = tmp_dir / "receipts.jsonl"
    spray_file = tmp_dir / "spray.json"
    heads_file = tmp_dir / "heads.json"
    cash_file = tmp_dir / "cash.json"
    boundaries_file = tmp_dir / "boundaries.json"

    boundaries = [{"ready_mono_ns": 100, "common_observed_end_mono_ns": 200}]
    with open(boundaries_file, "w", encoding="utf-8") as f:
        json.dump(boundaries, f)

    pair_rec = {
        "block": 1000,
        "trigger_hash": "0xtrig1",
        "candidate_hash": "0xcand1",
        "scope": "full_whitelist",
        "overlap_required": True,
        "mode": "immediate_next_transaction",
        "trigger_feed": {"mono_ns": 150},
        "candidate_feed": {"mono_ns": 160},
    }
    with open(pairs_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(pair_rec) + "\n")

    # Only provide trigger receipt, missing candidate receipt
    with open(receipts_file, "w", encoding="utf-8") as f:
        f.write(json.dumps({
            "tx_hash": "0xtrig1",
            "receipt": {"from": "0xuser1", "to": "0xpool", "status": "0x1", "gasUsed": "0x5000", "effectiveGasPrice": "0x10"},
        }) + "\n")

    with open(spray_file, "w", encoding="utf-8") as f:
        json.dump({"all_actor_rows": [], "top10_by_revert": []}, f)
    with open(heads_file, "w", encoding="utf-8") as f:
        json.dump({"selected_to": [], "unique_selected_tx": 0}, f)
    with open(cash_file, "w", encoding="utf-8") as f:
        json.dump([], f)

    res = run_cohort_profiling(
        pairs_path=pairs_file,
        pairs_receipts_path=receipts_file,
        spray_accounting_path=spray_file,
        heads_selection_path=heads_file,
        cash_cost_path=cash_file,
        boundaries_path=boundaries_file,
    )

    prov = res["input_provenance"]
    assert prov["missing_receipts"]["candidate"] == 1
    assert prov["missing_receipts"]["trigger"] == 0
    # Candidate was skipped due to missing receipt
    assert len(res["candidate_groups_ranking"]["ranked_groups"]) == 0


def test_outside_target_unknown_frequency():
    """Verify that candidate groups targeting outside the 12 selected targets are UNKNOWN, never zero."""
    tmp_dir = make_retained_tmpdir()
    pairs_file = tmp_dir / "pairs.jsonl"
    receipts_file = tmp_dir / "receipts.jsonl"
    spray_file = tmp_dir / "spray.json"
    heads_file = tmp_dir / "heads.json"
    cash_file = tmp_dir / "cash.json"
    boundaries_file = tmp_dir / "boundaries.json"

    boundaries = [{"ready_mono_ns": 100, "common_observed_end_mono_ns": 200}]
    with open(boundaries_file, "w", encoding="utf-8") as f:
        json.dump(boundaries, f)

    target_outside = "0x9999999999999999999999999999999999999999"
    pair_rec = {
        "block": 1000,
        "trigger_hash": "0xtrig1",
        "candidate_hash": "0xcand1",
        "scope": "full_whitelist",
        "overlap_required": True,
        "mode": "immediate_next_transaction",
        "trigger_feed": {"mono_ns": 150},
        "candidate_feed": {"mono_ns": 160},
    }
    with open(pairs_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(pair_rec) + "\n")

    with open(receipts_file, "w", encoding="utf-8") as f:
        f.write(json.dumps({
            "tx_hash": "0xcand1",
            "receipt": {
                "from": "0xbot1",
                "to": target_outside,
                "status": "0x1",
                "gasUsed": "0x5000",
                "effectiveGasPrice": "0x10",
                "logs": [{"topics": ["0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"]}],
            },
        }) + "\n")

    # Heads selection targets do NOT include target_outside
    selected_target = "0x1111111111111111111111111111111111111111"
    with open(heads_file, "w", encoding="utf-8") as f:
        json.dump({"selected_to": [selected_target], "unique_selected_tx": 500}, f)

    with open(spray_file, "w", encoding="utf-8") as f:
        json.dump({
            "all_actor_rows": [{"from": "0xbot1", "to": selected_target, "n": 100, "status1": 50, "revert": 50}],
            "top10_by_revert": [],
        }, f)
    with open(cash_file, "w", encoding="utf-8") as f:
        json.dump([], f)

    res = run_cohort_profiling(
        pairs_path=pairs_file,
        pairs_receipts_path=receipts_file,
        spray_accounting_path=spray_file,
        heads_selection_path=heads_file,
        cash_cost_path=cash_file,
        boundaries_path=boundaries_file,
    )

    ranked = res["candidate_groups_ranking"]["ranked_groups"]
    assert len(ranked) == 1
    grp = ranked[0]
    assert grp["in_selected_12_targets"] is False
    assert grp["window_attempt_frequency_status"] == "UNKNOWN_OUTSIDE_SELECTED_TARGETS"
    assert grp["denominators"]["denom_total_selected_target_calls"] == "UNKNOWN_OUTSIDE_SELECTED_TARGETS"
    assert grp["denominators"]["denom_total_selected_target_calls"] != 0
    assert grp["rates"]["adjacent_candidate_selected_call_intersection_fraction"] == "UNKNOWN_DENOMINATOR_UNAVAILABLE"


def test_shared_router_several_eoas():
    """Verify that public router is evaluated as shared by multiple EOAs and never a single bot."""
    tmp_dir = make_retained_tmpdir()
    pairs_file = tmp_dir / "pairs.jsonl"
    receipts_file = tmp_dir / "receipts.jsonl"
    spray_file = tmp_dir / "spray.json"
    heads_file = tmp_dir / "heads.json"
    cash_file = tmp_dir / "cash.json"
    boundaries_file = tmp_dir / "boundaries.json"

    boundaries = [{"ready_mono_ns": 100, "common_observed_end_mono_ns": 200}]
    with open(boundaries_file, "w", encoding="utf-8") as f:
        json.dump(boundaries, f)

    # 3 candidates from different EOAs to public router
    pairs = []
    receipts = []
    for i in range(3):
        th = f"0xtrig{i}"
        ch = f"0xcand{i}"
        pairs.append({
            "block": 1000 + i,
            "trigger_hash": th,
            "candidate_hash": ch,
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "trigger_feed": {"mono_ns": 150},
            "candidate_feed": {"mono_ns": 160},
        })
        receipts.append({
            "tx_hash": ch,
            "receipt": {
                "from": f"0xeoa{i}",
                "to": PUBLIC_ROUTER_ADDRESS,
                "status": "0x1",
                "gasUsed": "0x5000",
                "effectiveGasPrice": "0x10",
                "logs": [{"topics": ["0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"]}],
            },
        })

    with open(pairs_file, "w", encoding="utf-8") as f:
        for p in pairs:
            f.write(json.dumps(p) + "\n")
    with open(receipts_file, "w", encoding="utf-8") as f:
        for r in receipts:
            f.write(json.dumps(r) + "\n")

    # In spray all_actor_rows, router is called by 5 different EOAs
    actor_rows = [
        {"from": f"0xeoa{i}", "to": PUBLIC_ROUTER_ADDRESS, "n": 10, "status1": 10, "revert": 0, "gas_wei": 100}
        for i in range(5)
    ]
    with open(spray_file, "w", encoding="utf-8") as f:
        json.dump({"all_actor_rows": actor_rows, "top10_by_revert": []}, f)

    with open(heads_file, "w", encoding="utf-8") as f:
        json.dump({"selected_to": [PUBLIC_ROUTER_ADDRESS], "unique_selected_tx": 50}, f)
    with open(cash_file, "w", encoding="utf-8") as f:
        json.dump([], f)

    res = run_cohort_profiling(
        pairs_path=pairs_file,
        pairs_receipts_path=receipts_file,
        spray_accounting_path=spray_file,
        heads_selection_path=heads_file,
        cash_cost_path=cash_file,
        boundaries_path=boundaries_file,
    )

    router_eval = res["public_router_analysis"]
    assert router_eval["is_shared_by_multiple_eoas"] is True
    assert router_eval["is_single_bot"] is False
    assert router_eval["control_verdict"] == "SHARED_PUBLIC_ROUTER_NEVER_SINGLE_BOT"
    assert router_eval["unique_eoas_in_all_actor_rows"] == 5
    assert router_eval["unique_eoas_in_adjacent_candidates"] == 3


def test_mixed_tokens_and_unconvertible_cash():
    """Verify that unpriced/mixed tokens are not assumed zero, and reasons are provided."""
    tmp_dir = make_retained_tmpdir()
    pairs_file = tmp_dir / "pairs.jsonl"
    receipts_file = tmp_dir / "receipts.jsonl"
    spray_file = tmp_dir / "spray.json"
    heads_file = tmp_dir / "heads.json"
    cash_file = tmp_dir / "cash.json"
    boundaries_file = tmp_dir / "boundaries.json"

    boundaries = [{"ready_mono_ns": 100, "common_observed_end_mono_ns": 200}]
    with open(boundaries_file, "w", encoding="utf-8") as f:
        json.dump(boundaries, f)

    # 2 candidates: 1 in strict cash subset, 1 outside strict cash subset
    p1 = {
        "block": 1000,
        "trigger_hash": "0xtrig1",
        "candidate_hash": "0xcand_strict",
        "scope": "full_whitelist",
        "overlap_required": True,
        "mode": "immediate_next_transaction",
        "trigger_feed": {"mono_ns": 150},
        "candidate_feed": {"mono_ns": 160},
    }
    p2 = {
        "block": 1001,
        "trigger_hash": "0xtrig2",
        "candidate_hash": "0xcand_unpriced",
        "scope": "full_whitelist",
        "overlap_required": True,
        "mode": "immediate_next_transaction",
        "trigger_feed": {"mono_ns": 150},
        "candidate_feed": {"mono_ns": 160},
    }
    with open(pairs_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(p1) + "\n" + json.dumps(p2) + "\n")

    with open(receipts_file, "w", encoding="utf-8") as f:
        f.write(json.dumps({
            "tx_hash": "0xcand_strict",
            "receipt": {"from": "0xbot1", "to": "0xcontract", "status": "0x1", "gasUsed": "0x1000", "effectiveGasPrice": "0x10", "logs": []},
        }) + "\n")
        f.write(json.dumps({
            "tx_hash": "0xcand_unpriced",
            "receipt": {"from": "0xbot2", "to": "0xcontract", "status": "0x1", "gasUsed": "0x2000", "effectiveGasPrice": "0x10", "logs": []},
        }) + "\n")

    strict_subset = [
        {
            "tx_hash": "0xcand_strict",
            "cycle_token": "0xusdg",
            "raw_cash": 50000,
            "status": "CONFIRMED",
        }
    ]
    with open(spray_file, "w", encoding="utf-8") as f:
        json.dump({"all_actor_rows": [], "top10_by_revert": [], "strict_plain_cash_subset": strict_subset}, f)
    with open(heads_file, "w", encoding="utf-8") as f:
        json.dump({"selected_to": [], "unique_selected_tx": 0}, f)
    with open(cash_file, "w", encoding="utf-8") as f:
        json.dump([], f)

    res = run_cohort_profiling(
        pairs_path=pairs_file,
        pairs_receipts_path=receipts_file,
        spray_accounting_path=spray_file,
        heads_selection_path=heads_file,
        cash_cost_path=cash_file,
        boundaries_path=boundaries_file,
    )

    cg = res["cash_gas_subset_analysis"]
    assert cg["intersect_count"] == 1
    assert cg["non_intersect_candidates_count"] == 1
    assert cg["intersect_raw_cash_by_token"] == {"0xusdg": 50000}
    assert cg["valuation_rules"]["money_unknown_native_v4_or_outside"] == "NEVER_ASSUME_ZERO"
    assert "无法折算，原因是" in cg["valuation_rules"]["cannot_convert_reason"]


def test_changed_counts_and_dynamic_verdict_reversibility():
    """Verify that verdicts assemble purely from variables without hardcoded text."""
    tmp_dir = make_retained_tmpdir()
    pairs_file = tmp_dir / "pairs.jsonl"
    receipts_file = tmp_dir / "receipts.jsonl"
    spray_file = tmp_dir / "spray.json"
    heads_file = tmp_dir / "heads.json"
    cash_file = tmp_dir / "cash.json"
    boundaries_file = tmp_dir / "boundaries.json"

    boundaries = [{"ready_mono_ns": 100, "common_observed_end_mono_ns": 200}]
    with open(boundaries_file, "w", encoding="utf-8") as f:
        json.dump(boundaries, f)

    # Generate 35 pairs from the SAME bot -> tests non-degenerate threshold!
    pairs = []
    receipts = []
    for i in range(35):
        th = f"0xtrig_{i}"
        ch = f"0xcand_{i}"
        pairs.append({
            "block": 1000 + i,
            "trigger_hash": th,
            "candidate_hash": ch,
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "trigger_feed": {"mono_ns": 150},
            "candidate_feed": {"mono_ns": 160},
        })
        receipts.append({
            "tx_hash": ch,
            "receipt": {
                "from": "0xtop_bot",
                "to": "0xtarget",
                "status": "0x1",
                "gasUsed": "0x1000",
                "effectiveGasPrice": "0x10",
                "logs": [{"topics": ["0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"]}],
            },
        })

    with open(pairs_file, "w", encoding="utf-8") as f:
        for p in pairs:
            f.write(json.dumps(p) + "\n")
    with open(receipts_file, "w", encoding="utf-8") as f:
        for r in receipts:
            f.write(json.dumps(r) + "\n")

    # Mark 0xtop_bot as top4
    with open(spray_file, "w", encoding="utf-8") as f:
        json.dump({
            "all_actor_rows": [{"from": "0xtop_bot", "to": "0xtarget", "n": 100, "status1": 35, "revert": 65, "gas_wei": 1000}],
            "top10_by_revert": [{"from": "0xtop_bot", "to": "0xtarget", "n": 100, "revert": 65}],
        }, f)
    with open(heads_file, "w", encoding="utf-8") as f:
        json.dump({"selected_to": ["0xtarget"], "unique_selected_tx": 100}, f)
    with open(cash_file, "w", encoding="utf-8") as f:
        json.dump([], f)

    res = run_cohort_profiling(
        pairs_path=pairs_file,
        pairs_receipts_path=receipts_file,
        spray_accounting_path=spray_file,
        heads_selection_path=heads_file,
        cash_cost_path=cash_file,
        boundaries_path=boundaries_file,
    )

    t4 = res["top4_high_revert_explanation"]
    assert t4["top4_explained_count"] == 35
    assert t4["non_top4_explained_count"] == 0
    assert t4["top4_explained_rate"] == 1.0

    # Because n=35 >= 30, group is NON_DEGENERATE
    deg = res["degeneracy_summary"]
    assert deg["non_degenerate_groups_count"] == 1
    assert deg["degenerate_groups_count"] == 0
    assert deg["overall_status"] == "PARTIAL_DEGENERATE_0_OF_1"

    # Verdict sentences dynamically reflect 35 and 100.0%
    sentences = " ".join(res["assembled_verdict_sentences"])
    assert "Top 4 高 Revert 发起方解释了 35 笔候选交易 (100.0000%)" in sentences
    assert "共有 1 个组达到非退化门槛" in sentences


def test_real_foreground_pipeline():
    """Run profiling directly on the real primary artifacts and assert verified counts."""
    pairs_file = REAL_ARTIFACT_DIR / "pairs.jsonl"
    receipts_file = REAL_ARTIFACT_DIR / "pairs_receipts.jsonl"
    spray_file = REAL_ARTIFACT_DIR / "actual_spray_accounting.json"
    heads_file = REAL_ARTIFACT_DIR / "heads_selection_summary.json"
    cash_file = REAL_ARTIFACT_DIR / "cash_cost_subset_comparison.json"
    boundaries_file = REAL_BOUNDARIES_PATH

    res = run_cohort_profiling(
        pairs_path=pairs_file,
        pairs_receipts_path=receipts_file,
        spray_accounting_path=spray_file,
        heads_selection_path=heads_file,
        cash_cost_path=cash_file,
        boundaries_path=boundaries_file,
    )

    rec = res["reconciliation"]
    assert rec["accepted_count"] == 821
    assert rec["delta"] == 0
    assert rec["status"] == "EXACT_RECONCILED"

    prov = res["input_provenance"]
    assert prov["receipts_raw_count"] == 1501
    assert prov["missing_receipts"]["candidate"] == 0
    assert prov["missing_receipts"]["trigger"] == 0

    t4 = res["top4_high_revert_explanation"]
    assert t4["top4_explained_count"] == 16
    assert t4["non_top4_explained_count"] == 805
    assert abs(t4["top4_explained_rate"] - (16 / 821)) < 1e-6

    # Groups count
    assert res["candidate_groups_ranking"]["total_groups"] == 452

    # Public router check
    router_info = res["public_router_analysis"]
    assert router_info["address"] == PUBLIC_ROUTER_ADDRESS
    assert router_info["unique_eoas_in_all_actor_rows"] == 4407
    assert router_info["unique_eoas_in_adjacent_candidates"] == 12
    assert router_info["is_shared_by_multiple_eoas"] is True
    assert router_info["control_verdict"] == "SHARED_PUBLIC_ROUTER_NEVER_SINGLE_BOT"

    # Intersect with strict 146 cash subset
    cg = res["cash_gas_subset_analysis"]
    assert cg["strict_146_subset_total"] == 146
    assert cg["intersect_count"] == 8
    assert cg["non_intersect_candidates_count"] == 813
    assert cg["intersect_actual_gas_wei"] == 53802697834000
    assert "0x5fc5360d0400a0fd4f2af552add042d716f1d168" in cg["intersect_raw_cash_by_token"]

    # Degeneracy check
    deg = res["degeneracy_summary"]
    assert deg["small_sample_threshold"] == 30
    assert deg["degenerate_groups_count"] == 452
    assert deg["non_degenerate_groups_count"] == 0
    assert deg["overall_status"] == "ALL_GROUPS_DEGENERATE_SMALL_SAMPLE"

    # Epistemological check
    epi = res["epistemological_bounds"]
    assert epi["same_controller"] == "UNKNOWN"
    assert epi["causal_trigger"] == "UNKNOWN"
    assert epi["blind"] == "UNKNOWN"
    assert epi["private_channel"] == "UNKNOWN"
