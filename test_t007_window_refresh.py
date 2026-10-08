#!/usr/bin/env python3
"""
Test Suite for T007q Window Refresh Policy Diagnostic
-----------------------------------------------------
Covers:
- Exact age field distinctions (seq2, seq3)
- In-memory tar loading without disk extraction or deletion
- ABI decoding: clean 32-byte address pad with zero check, 4 words uint8 direction
- Regressions & Counterexamples:
    * dirty address pad (non-zero padding)
    * plain 20-byte address rejection
    * mismatched raw amount / min profit vs plan
    * min profit below floor rejection
    * owner_verified & RPC ok not exact True (bool string, int)
    * missing / invalid quote_token_usd (no implicit 1)
    * duplicate conflicting / mixed events
    * pipeline / sequence / order full identity binding
    * negative / bool / missing ages remain UNKNOWN (never 0)
- Degeneracy detection for small groups (n < 5)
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
    decode_skipped_data,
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


def test_clean_address_pad_valid_and_dirty_counterexamples():
    """Verify clean 32-byte address pads, and reject dirty pads or 20-byte plain addresses."""
    # Valid 32-byte zero padded
    pad64 = "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73"
    assert clean_address_pad(pad64) == "0x0bd7d308f8e1639fab988df18a8011f41eacad73"

    # Dirty padding (non-zero leading 12 bytes) must raise ValueError
    dirty_pad = "0x0000000000000000000000010bd7d308f8e1639fab988df18a8011f41eacad73"
    with pytest.raises(ValueError, match="Dirty address pad detected"):
        clean_address_pad(dirty_pad)

    # 20-byte plain address must raise ValueError (must be 32-byte padded topic)
    addr40 = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    with pytest.raises(ValueError, match="must be 32-byte padded address, got 20-byte"):
        clean_address_pad(addr40)

    # Invalid length
    with pytest.raises(ValueError, match="Invalid topic address format"):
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


def test_decode_skipped_data():
    sample_data = (
        "0x"
        "0000000000000000000000000000000000000000000000000000000000000000"
        "000000000000000000000000000000000000000000000000353c5ac17519f209"
    )
    guard_idx, observed = decode_skipped_data(sample_data)
    assert guard_idx == 0
    assert observed == int("353c5ac17519f209", 16)

    with pytest.raises(ValueError):
        decode_skipped_data("0x1234")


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


def test_mismatched_raw_amount_regression(base_data):
    """Counterexample: event amount_in != plan amountIn must raise ValueError."""
    mutated_fs = copy.deepcopy(base_data["fs_records"])
    # Find ArbExecuted row
    for r in mutated_fs:
        if r.get("outcome") == "ArbExecuted":
            # Tamper with event data amount_in
            w0, w1, w2, w3 = decode_executed_data(r["events"][0]["raw"]["data"])
            bad_w1 = w1 + 1000
            new_data = f"0x{w0:064x}{bad_w1:064x}{w2:064x}{w3:064x}"
            r["events"][0]["raw"]["data"] = new_data
            break
    with pytest.raises(ValueError, match="amount_in mismatch"):
        parse_and_validate_fillsim(mutated_fs, base_data["candidates"], base_data["plan_config"])


def test_floor_violation_regression(base_data):
    """Counterexample: plan minProfit < min_profit_floor must raise ValueError."""
    mutated_sc = copy.deepcopy(base_data["sc_records"])
    for r in mutated_sc:
        if r.get("record") == "plan_built":
            # Set floor higher than min_profit_raw
            r["min_profit_floor"] = int(r["min_profit_raw"]) + 100000
            break
    with pytest.raises(ValueError, match="min_profit_raw .* < min_profit_floor"):
        parse_and_validate_candidates(mutated_sc)


def test_bools_owner_and_rpc_regression(base_data):
    """Counterexample: owner_verified or RPC ok as bool string / int instead of exact True."""
    # Test owner_verified = "true" (string)
    mutated_fs = copy.deepcopy(base_data["fs_records"][:2])
    mutated_fs[0]["owner_verified"] = "true"
    with pytest.raises(ValueError, match="owner_verified is not exact True"):
        parse_and_validate_fillsim(mutated_fs, base_data["candidates"], base_data["plan_config"])

    # Test eth_call.ok = 1 (int)
    mutated_fs2 = copy.deepcopy(base_data["fs_records"][:2])
    mutated_fs2[0]["eth_call"]["ok"] = 1
    with pytest.raises(ValueError, match="eth_call.ok is not exact True"):
        parse_and_validate_fillsim(mutated_fs2, base_data["candidates"], base_data["plan_config"])

    # Test debug_trace_call.ok = False
    mutated_fs3 = copy.deepcopy(base_data["fs_records"][:2])
    mutated_fs3[0]["debug_trace_call"]["ok"] = False
    with pytest.raises(ValueError, match="debug_trace_call.ok is not exact True"):
        parse_and_validate_fillsim(mutated_fs3, base_data["candidates"], base_data["plan_config"])


def test_missing_and_invalid_quote_usd_regression(base_data):
    """Counterexample: missing or non-positive declared quote_token_usd must raise ValueError."""
    mutated_sc = copy.deepcopy(base_data["sc_records"])
    for r in mutated_sc:
        if r.get("record") == "plan_built":
            r["quote_token_usd"] = None
            break
    with pytest.raises(ValueError, match="Missing or invalid quote_token_usd"):
        parse_and_validate_candidates(mutated_sc)

    mutated_sc2 = copy.deepcopy(base_data["sc_records"])
    for r in mutated_sc2:
        if r.get("record") == "plan_built":
            r["quote_token_usd"] = "-1.5"
            break
    with pytest.raises(ValueError, match="Non-positive or non-finite quote_token_usd"):
        parse_and_validate_candidates(mutated_sc2)


def test_duplicate_conflicting_events_regression(base_data):
    """Counterexample: duplicate or mixed events in single row must be rejected."""
    mutated_fs = copy.deepcopy(base_data["fs_records"][:2])
    # Add a duplicate / second event to row 0
    mutated_fs[0]["events"].append(copy.deepcopy(mutated_fs[0]["events"][0]))
    with pytest.raises(ValueError, match="Duplicate or mixed events detected"):
        parse_and_validate_fillsim(mutated_fs, base_data["candidates"], base_data["plan_config"])


def test_seq_full_identity_binding_regression(base_data):
    """Counterexample: pipeline, calldata, order_id, or token ordering mismatch must be rejected."""
    # Pipeline mismatch
    mutated_fs = copy.deepcopy(base_data["fs_records"][:2])
    mutated_fs[0]["pipeline"] = "arbitrary-other-pipeline"
    with pytest.raises(ValueError, match="Pipeline mismatch"):
        parse_and_validate_fillsim(mutated_fs, base_data["candidates"], base_data["plan_config"])

    # Calldata mismatch
    mutated_fs2 = copy.deepcopy(base_data["fs_records"][:2])
    mutated_fs2[0]["calldata"] = "0xdeadbeef"
    with pytest.raises(ValueError, match="Calldata mismatch"):
        parse_and_validate_fillsim(mutated_fs2, base_data["candidates"], base_data["plan_config"])

    # order_id mismatch
    mutated_fs3 = copy.deepcopy(base_data["fs_records"][:2])
    mutated_fs3[0]["order_id"] = "wrong-order-id"
    with pytest.raises(ValueError, match="order_id mismatch"):
        parse_and_validate_fillsim(mutated_fs3, base_data["candidates"], base_data["plan_config"])

    # Token ordering mismatch (swap topics[1] and topics[2] for ArbExecuted)
    mutated_fs4 = copy.deepcopy(base_data["fs_records"])
    for r in mutated_fs4:
        if r.get("outcome") == "ArbExecuted":
            t = r["events"][0]["raw"]["topics"]
            r["events"][0]["raw"]["topics"] = [t[0], t[2], t[1]]
            break
    with pytest.raises(ValueError, match="tokenQuote mismatch"):
        parse_and_validate_fillsim(mutated_fs4, base_data["candidates"], base_data["plan_config"])


def test_missing_and_malformed_ages_remain_unknown(base_data):
    """Regression: bool, negative, or missing ages remain UNKNOWN, never fail-open to 0."""
    mutated_candidates = copy.deepcopy(base_data["candidates"])
    # Age as bool
    mutated_candidates[1]["local_window_age_blocks"] = True
    mutated_candidates[1]["quote_block"] = True
    # Age as negative
    mutated_candidates[2]["local_window_age_blocks"] = -5

    summary = run_counterfactual_diagnostics(mutated_candidates, base_data["fillsim_events"])
    assert summary["per_plan_metrics"][1]["window_age"] is None
    assert summary["per_plan_metrics"][1]["last_event_age"] is None
    assert summary["per_plan_metrics"][2]["window_age"] is None

    off1_w1 = summary["offsets"]["1"]["window_age"]["1"]
    assert off1_w1["unknown_count"] >= 2


def test_dynamic_verdicts_flipping(base_data):
    """Verify verdicts are dynamically assembled from variables and flip accordingly."""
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
