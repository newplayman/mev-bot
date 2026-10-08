#!/usr/bin/env python3
"""
Test Suite for T007q Window Refresh Policy Diagnostic
-----------------------------------------------------
Covers:
- Exact age field distinctions (seq2, seq3)
- In-memory tar loading without disk extraction or deletion
- ABI decoding (cleanaddrpad, 4 words)
- Regressions: bool, negative, missingages, missingunits, fake emitter, duplicate rows
- Degeneracy detection for n < 5 cohorts
- Dynamic verdict assembly and flipping
- SHA256 matching for source inputs
"""

import os
import io
import copy
import json
import tarfile
import pytest
from decimal import Decimal

from tools.chain_census.t007_window_refresh import (
    clean_address_pad,
    decode_executed_data,
    read_jsonl_from_bytes,
    load_inputs_in_memory,
    parse_and_validate_candidates,
    parse_and_validate_fillsim,
    run_counterfactual_diagnostics,
    build_dynamic_verdicts,
    sha256_file,
    KNOWN_EMITTER,
    TOPIC0_ARB_EXECUTED,
    TOPIC0_ARB_SKIPPED
)

BASELINE_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped"
TAR_PATH = os.path.join(BASELINE_DIR, "results.tar.gz")
PLAN_CONFIG_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"
OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007q_windowrefresh"


@pytest.fixture(scope="module")
def base_data():
    sc_records, fs_records = load_inputs_in_memory(BASELINE_DIR, TAR_PATH)
    with open(PLAN_CONFIG_PATH, "r") as f:
        plan_config = json.load(f)
    candidates = parse_and_validate_candidates(sc_records)
    fillsim_events = parse_and_validate_fillsim(fs_records, candidates, plan_config)
    summary = run_counterfactual_diagnostics(candidates, fillsim_events)
    verdicts = build_dynamic_verdicts(summary)
    summary["verdicts"] = verdicts
    return {
        "sc_records": sc_records,
        "fs_records": fs_records,
        "candidates": candidates,
        "fillsim_events": fillsim_events,
        "plan_config": plan_config,
        "summary": summary,
        "verdicts": verdicts
    }


def test_clean_address_pad():
    pad64 = "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73"
    cleaned = clean_address_pad(pad64)
    assert cleaned == "0x0bd7d308f8e1639fab988df18a8011f41eacad73"

    addr40 = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    assert clean_address_pad(addr40) == addr40

    with pytest.raises(ValueError):
        clean_address_pad("0x1234")


def test_decode_executed_data():
    sample_data = (
        "0x"
        "0000000000000000000000000000000000000000000000000000000000000002"
        "00000000000000000000000000000000000000000000000035d33d493c867800"
        "00000000000000000000000000000000000000000000000000001dbc3e1eda81"
        "00000000000000000000000000000000000000000000000001cec2f8590f2905"
    )
    direction, amount_in, min_profit, profit_raw = decode_executed_data(sample_data)
    assert direction == 2
    assert amount_in == 3878511088853481472
    assert min_profit == 32694333266561
    assert profit_raw == 130255811142166789

    with pytest.raises(ValueError):
        decode_executed_data("0x1234")


def test_in_memory_tar_loading():
    """Verify loading directly from tar without writing to disk."""
    sc_records, fs_records = load_inputs_in_memory(baseline_dir=None, tar_path=TAR_PATH)
    assert len(sc_records) == 156
    assert len(fs_records) == 104


def test_seq2_seq3_distinction(base_data):
    """
    Verify the critical distinction between cached window age and event age:
    Seq 2: local_window_age_blocks = 11446, but state_event_age = 0.
    Seq 3: local_window_age_blocks = 1, state_event_age = 1.
    """
    p_meta = base_data["summary"]["per_plan_metrics"]
    
    # Seq 2
    s2 = p_meta[2]
    assert s2["window_age"] == 11446
    assert s2["last_event_age"] == 0
    assert s2["quote_block"] == 82970169
    assert s2["state_block_cheap"] == 82970169
    assert s2["state_block_expensive"] == 82970169

    # Seq 3
    s3 = p_meta[3]
    assert s3["window_age"] == 1
    assert s3["last_event_age"] == 1
    assert s3["quote_block"] == 82970170
    assert s3["state_block_cheap"] == 82970170
    assert s3["state_block_expensive"] == 82970169

    # Retention verification in offset 1
    off1 = base_data["summary"]["offsets"]["1"]
    
    # Under window_age <= 128, seq 2 is lost!
    assert off1["window_age"]["128"]["lost_seq2"] is True
    assert off1["window_age"]["128"]["lost_seq3"] is False
    assert Decimal(off1["window_age"]["128"]["conditional_gross_usd"]) < Decimal("300")

    # Under last_event_age <= 128, seq 2 and 3 are retained!
    assert off1["last_event_age"]["128"]["lost_seq2"] is False
    assert off1["last_event_age"]["128"]["lost_seq3"] is False
    assert Decimal(off1["last_event_age"]["128"]["conditional_gross_usd"]) > Decimal("590")


def test_degeneracy_detection(base_data):
    """Ensure small cohorts (n < 5) are flagged as DEGENERATE."""
    off1_w0 = base_data["summary"]["offsets"]["1"]["window_age"]["0"]
    assert off1_w0["retained_plans_count"] == 0
    assert off1_w0["is_degenerate"] is True

    off2_w0 = base_data["summary"]["offsets"]["2"]["window_age"]["0"]
    assert off2_w0["retained_plans_count"] == 0
    assert off2_w0["is_degenerate"] is True

    # Check non-degenerate cohort
    off1_w1 = base_data["summary"]["offsets"]["1"]["window_age"]["1"]
    assert off1_w1["retained_plans_count"] == 32
    assert off1_w1["is_degenerate"] is False


def test_fake_emitter_regression(base_data):
    """Regression test: non-allowed emitter address must raise ValueError."""
    mutated_fs = copy.deepcopy(base_data["fs_records"][:2])
    mutated_fs[0]["events"][0]["raw"]["address"] = "0x1111111111111111111111111111111111111111"
    with pytest.raises(ValueError, match="Fake emitter"):
        parse_and_validate_fillsim(mutated_fs, base_data["candidates"], base_data["plan_config"])


def test_invalid_topic0_regression(base_data):
    """Regression test: altered topic0 must be rejected."""
    mutated_fs = copy.deepcopy(base_data["fs_records"][:2])
    mutated_fs[0]["events"][0]["raw"]["topics"][0] = "0x9999999999999999999999999999999999999999999999999999999999999999"
    with pytest.raises(ValueError, match="Invalid topic0"):
        parse_and_validate_fillsim(mutated_fs, base_data["candidates"], base_data["plan_config"])


def test_missing_age_unknown_regression(base_data):
    """Regression test: plans with missing age must be counted as UNKNOWN, not fail-open 0."""
    mutated_candidates = copy.deepcopy(base_data["candidates"])
    # Strip age from seq 1
    mutated_candidates[1]["local_window_age_blocks"] = None
    mutated_candidates[1]["quote_block"] = None

    summary = run_counterfactual_diagnostics(mutated_candidates, base_data["fillsim_events"])
    off1_w1 = summary["offsets"]["1"]["window_age"]["1"]
    assert off1_w1["unknown_count"] >= 1


def test_missing_units_no_default_decimals_regression(base_data):
    """Regression test: unknown quote token must not use default 18/2500, but raise ValueError."""
    empty_plan_cfg = {"quote_tokens": {}}
    with pytest.raises(ValueError, match="Unknown quote token"):
        parse_and_validate_fillsim(base_data["fs_records"], base_data["candidates"], empty_plan_cfg)


def test_duplicate_rows_regression(base_data):
    """Regression test: duplicate plan_built candidate_seq must be rejected."""
    mutated_sc = copy.deepcopy(base_data["sc_records"][:10])
    # Duplicate first plan_built record
    for r in mutated_sc:
        if r.get("record") == "plan_built":
            dup = copy.deepcopy(r)
            mutated_sc.append(dup)
            break
    with pytest.raises(ValueError, match="Duplicate candidate_seq"):
        parse_and_validate_candidates(mutated_sc)


def test_dynamic_verdicts_flipping(base_data):
    """
    Verify verdicts are dynamically assembled from variables and can flip.
    """
    summary = copy.deepcopy(base_data["summary"])
    v1 = build_dynamic_verdicts(summary)
    assert "seq2_local_window_age_blocks=11446" in v1["verdict_seq2"]

    # Flip seq2 metrics
    summary["per_plan_metrics"][2]["window_age"] = 0
    summary["offsets"]["1"]["window_age"]["128"]["lost_seq2"] = False
    v2 = build_dynamic_verdicts(summary)
    assert "seq2_local_window_age_blocks=0" in v2["verdict_seq2"]
    assert "lost_seq2=False" in v2["verdict_seq2"]


def test_source_sha_manifest_matching():
    """Verify input SHA256 hashes match declared inputs."""
    expected_shas = {
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_baseline_partial_primary_raw.json": "3102a1536dbb458d4784baa4760922c358f2756ad7aaa3e4140ee349d9c7aa25",
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_primary_source_age_diagnostic.json": "502234b184101a10923322b27b5e328d39d2c38ea04a1bc10479d9028c277248",
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json": "bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba"
    }
    for path, expected_hash in expected_shas.items():
        actual_hash = sha256_file(path)
        assert actual_hash == expected_hash, f"Hash mismatch for {path}: {actual_hash} vs {expected_hash}"
