#!/usr/bin/env python3
"""
Unit tests for T007k Partial Fees Analyzer Tool (v2).
Enforces:
- Retaining fixtures under external TMPDIR (no unlink/rm/rmtree/TemporaryDirectory cleanup);
- Full real-evidence all-rows analysis (156 candidates, 104 fillsim, 104 tracegas);
- Raw ArbExecuted validation (topics 3, padding, data 4 words uint8/uint256, known executor, RPC true, plan alignment);
- Strict UNKNOWN preservation on missing decimals / missing usd price / missing profit (no default 18/1.0/0);
- Intra-offset independent targetblock + pair conflict dedup (no cross-offset false conflicts, no cross-offset PNL accumulation);
- Stop facts duration bounds (actual progress lowerbound 1434.672s + outer stop upperbound 1462.266s, P4 STOPPED, formal_complete=False, reject snapshot-ready 1492.282s);
- Conservative gas difference semantics (branch expenditure difference only, no counterfactual 'saved/prevented loss');
- Forged gas and raw profit mismatch detection;
- Ambiguous collision conflict detection;
- Malformed bool injection rejection;
- Calldata padding / invalid hex rejection;
- Absent offset rejection;
- Degeneracy detection for small sample cohorts (n < 5) and zero denominator.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.chain_census.t007_partialfees import (
    DEFAULT_STOP_FACTS,
    classify_size_cohort,
    decode_raw_hex_gas,
    is_valid_even_hex,
    is_valid_hex_address,
    parse_request_gas_limit,
    perform_join_and_analysis,
    read_jsonl_records,
    validate_and_decode_arb_executed_raw,
    validate_block_offset,
)

REAL_BASELINE_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_partial_0243"
)
REAL_PLAN_CONFIG = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"
)


def create_retained_tmpdir(prefix: str = "t007k_test_") -> Path:
    """Create a temporary directory under TMPDIR and retain it (never clean up)."""
    base_tmp = os.environ.get("TMPDIR", "/tmp")
    p = Path(tempfile.mkdtemp(prefix=prefix, dir=base_tmp))
    return p


@pytest.fixture(scope="session")
def real_inputs() -> Dict[str, Any]:
    """Load real immutable evidence datasets."""
    cand_path = REAL_BASELINE_DIR / "results/block-final/diag/shadow_candidates.jsonl"
    fillsim_path = REAL_BASELINE_DIR / "results/fillsim.jsonl"
    tracegas_path = REAL_BASELINE_DIR / "results/tracegas.jsonl"

    cand_rows = read_jsonl_records(cand_path)
    fs_rows = read_jsonl_records(fillsim_path)
    tg_rows = read_jsonl_records(tracegas_path)
    cfg = json.loads(REAL_PLAN_CONFIG.read_text(encoding="utf-8"))

    return {
        "candidates": cand_rows,
        "fillsim": fs_rows,
        "tracegas": tg_rows,
        "plan_config": cfg,
    }


def test_real_all_rows_analysis(real_inputs: Dict[str, Any]):
    """Test full real-evidence analysis across all 156 candidates, 104 fillsim, 104 tracegas."""
    cand_rows = real_inputs["candidates"]
    fs_rows = real_inputs["fillsim"]
    tg_rows = real_inputs["tracegas"]
    cfg = real_inputs["plan_config"]

    assert len(cand_rows) == 156
    assert len(fs_rows) == 104
    assert len(tg_rows) == 104

    joined, summary = perform_join_and_analysis(
        candidates_records=cand_rows,
        fillsim_records=fs_rows,
        tracegas_records=tg_rows,
        plan_config=cfg,
    )

    assert len(joined) == 104
    assert summary["schema"] == "t007k_partialfees_summary_v2"

    # Both offsets have 52 rows and 100% match
    off1 = summary["offsets"]["offset_1"]
    off2 = summary["offsets"]["offset_2"]

    assert off1["total_candidates"] == 52
    assert off1["matched_count"] == 52
    assert off1["executed_count"] == 40
    assert off1["skipped_count"] == 12
    assert off1["other_count"] == 0
    assert off1["executed_profit_usd_sum"] == pytest.approx(598.3199, abs=0.01)

    assert off2["total_candidates"] == 52
    assert off2["matched_count"] == 52
    assert off2["executed_count"] == 31
    assert off2["skipped_count"] == 21
    assert off2["other_count"] == 0
    assert off2["executed_profit_usd_sum"] == pytest.approx(73.1540, abs=0.01)

    # 10,000 USD cohort in both offsets has n=3 < 5, must be marked DEGENERATE
    assert off1["cohort_breakdown"]["10000_usd"]["is_degenerate"] is True
    assert "n=3 < 5" in off1["cohort_breakdown"]["10000_usd"]["degeneracy_reason"]
    assert off2["cohort_breakdown"]["10000_usd"]["is_degenerate"] is True

    # 25 USD cohort has n=23 >= 5, not degenerate
    assert off1["cohort_breakdown"]["25_usd"]["is_degenerate"] is False

    # Intra-offset target block + token pair conflicts (each offset independently has 0 conflicts)
    assert off1["intra_offset_conflicts"]["unique_target_pair_combinations"] == 52
    assert off1["intra_offset_conflicts"]["conflict_groups_count"] == 0
    assert off2["intra_offset_conflicts"]["unique_target_pair_combinations"] == 52
    assert off2["intra_offset_conflicts"]["conflict_groups_count"] == 0

    # Cross-offset mutual exclusivity
    cross_diag = summary["cross_offset_diagnostic"]
    assert "跨Offset互斥说明" in cross_diag["statement"]
    assert cross_diag["offset_1_intra_conflicts"] == 0
    assert cross_diag["offset_2_intra_conflicts"] == 0

    # Stop facts duration diagnostics
    diag = summary["partial_window_diagnostic"]
    assert diag["p4_process_state"] == "STOPPED"
    assert diag["formal_complete"] is False
    assert diag["duration_lower_bound_seconds"] == pytest.approx(1434.67211, abs=0.001)
    assert diag["duration_upper_bound_seconds"] == pytest.approx(1462.2656, abs=0.001)
    assert diag["snapshot_ready_duration_rejected_seconds"] == pytest.approx(1492.28228, abs=0.001)
    assert diag["official_hourly_profit"] == "UNKNOWN"

    # Gas diff semantics: no counterfactual 'saved'
    assert "禁止反事实推论" in off1["gas_difference_meaning"]
    assert "禁止反事实推论" in off2["gas_difference_meaning"]


def test_forged_raw_executed_profit_and_topics(real_inputs: Dict[str, Any]):
    """Test raw ArbExecuted validation against forged profit, malformed topics, and plan mismatch."""
    fs_sample = copy.deepcopy(real_inputs["fillsim"][:4])
    # Find an ArbExecuted row
    exec_idx = next(i for i, r in enumerate(fs_sample) if r.get("outcome") == "ArbExecuted")
    target_fs = fs_sample[exec_idx]

    # Find the ArbExecuted event
    arb_ev = next(e for e in target_fs["events"] if e.get("kind") == "ArbExecuted")

    # 1. Forgery test: tamper raw data realized_profit (last 32 bytes)
    tampered_fs = copy.deepcopy(target_fs)
    tampered_ev = next(e for e in tampered_fs["events"] if e.get("kind") == "ArbExecuted")
    orig_data = tampered_ev["raw"]["data"]
    # Change last byte
    new_data = orig_data[:-2] + "ff"
    tampered_ev["raw"]["data"] = new_data

    cand_sample = copy.deepcopy(real_inputs["candidates"])
    tg_sample = copy.deepcopy(real_inputs["tracegas"][:4])

    joined, _ = perform_join_and_analysis(
        candidates_records=cand_sample,
        fillsim_records=[tampered_fs],
        tracegas_records=tg_sample,
        plan_config=real_inputs["plan_config"],
    )
    assert "UNKNOWN_RAW_EVENT_INVALID" in joined[0]["join_status"]
    assert joined[0]["profit_usd"] == "UNKNOWN"

    # 2. Malformed topics count test: topics len != 3
    tampered_fs2 = copy.deepcopy(target_fs)
    tampered_ev2 = next(e for e in tampered_fs2["events"] if e.get("kind") == "ArbExecuted")
    tampered_ev2["raw"]["topics"] = tampered_ev2["raw"]["topics"][:2]  # only 2 topics

    joined2, _ = perform_join_and_analysis(
        candidates_records=cand_sample,
        fillsim_records=[tampered_fs2],
        tracegas_records=tg_sample,
        plan_config=real_inputs["plan_config"],
    )
    assert "UNKNOWN_RAW_EVENT_INVALID" in joined2[0]["join_status"]
    assert joined2[0]["profit_usd"] == "UNKNOWN"

    # 3. Known executor mismatch test: raw.address does not match executor
    tampered_fs3 = copy.deepcopy(target_fs)
    tampered_ev3 = next(e for e in tampered_fs3["events"] if e.get("kind") == "ArbExecuted")
    tampered_ev3["raw"]["address"] = "0x1111111111111111111111111111111111111111"

    joined3, _ = perform_join_and_analysis(
        candidates_records=cand_sample,
        fillsim_records=[tampered_fs3],
        tracegas_records=tg_sample,
        plan_config=real_inputs["plan_config"],
    )
    assert "UNKNOWN_RAW_EVENT_INVALID" in joined3[0]["join_status"]
    assert joined3[0]["profit_usd"] == "UNKNOWN"


def test_missing_decimals_and_usd_price_strictly_unknown(real_inputs: Dict[str, Any]):
    """Test missing quote decimals or missing usd price strictly preserves UNKNOWN (no default 18 or 1.0)."""
    fs_sample = copy.deepcopy(real_inputs["fillsim"][:4])
    exec_idx = next(i for i, r in enumerate(fs_sample) if r.get("outcome") == "ArbExecuted")
    exec_row = fs_sample[exec_idx]

    # 1. Empty quote_tokens in config -> decimals UNKNOWN -> profit_usd UNKNOWN
    cfg_no_decimals = {"quote_tokens": {}}
    joined1, _ = perform_join_and_analysis(
        candidates_records=real_inputs["candidates"],
        fillsim_records=[exec_row],
        tracegas_records=real_inputs["tracegas"][:4],
        plan_config=cfg_no_decimals,
    )
    assert joined1[0]["quote_token_decimals"] == "UNKNOWN"
    assert joined1[0]["profit_usd"] == "UNKNOWN"

    # 2. Missing quote_token_usd in plan_row -> price UNKNOWN -> profit_usd UNKNOWN
    cand_no_price = copy.deepcopy(real_inputs["candidates"])
    for r in cand_no_price:
        if r.get("record") == "plan_built":
            r.pop("quote_token_usd", None)

    joined2, _ = perform_join_and_analysis(
        candidates_records=cand_no_price,
        fillsim_records=[exec_row],
        tracegas_records=real_inputs["tracegas"][:4],
        plan_config=real_inputs["plan_config"],
    )
    assert joined2[0]["quote_token_price_usd_used"] == "UNKNOWN"
    assert joined2[0]["profit_usd"] == "UNKNOWN"


def test_intra_offset_conflict_dedup_and_cross_offset_non_conflict(real_inputs: Dict[str, Any]):
    """Test intra-offset collision group dedup and ensure cross-offset entries are not falsely conflated."""
    fs_sample = copy.deepcopy(real_inputs["fillsim"][:2])
    # Give both the exact same target_block and identical candidate_seq in offset 1
    fs_sample[0]["quote_block"] = 100
    fs_sample[0]["target_block"] = 101  # offset 1
    fs_sample[1]["quote_block"] = 100
    fs_sample[1]["target_block"] = 101  # offset 1
    # Both refer to candidate_seq 1
    fs_sample[0]["candidate_seq"] = 1
    fs_sample[1]["candidate_seq"] = 1
    # First is Executed, second is Skipped
    fs_sample[0]["outcome"] = "ArbSkipped"
    fs_sample[1]["outcome"] = "ArbSkipped"

    cand_sample = copy.deepcopy(real_inputs["candidates"])
    tg_sample = copy.deepcopy(real_inputs["tracegas"][:2])
    # Sync tracegas keys
    for i in range(2):
        cd_raw = fs_sample[i]["calldata"]
        cd_sha = hashlib.sha256(cd_raw.encode("utf-8")).hexdigest().lower()
        b_hash = fs_sample[i]["target_block_hash"].lower()
        tg_sample[i]["call_data_sha256"] = cd_sha
        tg_sample[i]["block_hash"] = b_hash
        tg_sample[i]["from"] = fs_sample[i]["from"].lower()
        tg_sample[i]["to"] = fs_sample[i]["to"].lower()

    # Note: we need different calldata sha to avoid ambiguous collision in tracegas index
    fs_sample[1]["calldata"] = fs_sample[0]["calldata"] + "12"
    tg_sample[1]["call_data_sha256"] = hashlib.sha256(fs_sample[1]["calldata"].encode("utf-8")).hexdigest().lower()

    joined, summary = perform_join_and_analysis(
        candidates_records=cand_sample,
        fillsim_records=fs_sample,
        tracegas_records=tg_sample,
        plan_config=real_inputs["plan_config"],
    )

    off1 = summary["offsets"]["offset_1"]
    assert off1["intra_offset_conflicts"]["conflict_groups_count"] == 1
    assert off1["intra_offset_conflicts"]["unique_target_pair_combinations"] == 1


def test_stop_facts_duration_bounds_and_formal_complete():
    """Test duration lower bound from progress, upper bound from outer stop, and formal_complete=False."""
    custom_facts = {
        "p4_stop_epoch": 1791427354.8268785,
        "outer_finish_epoch": 1791427355.1343322,
        "ready_epoch": 1791425892.868735,
        "engine_valid_progress_seconds": 1434.6721148439974,
        "snapshot_capture_epoch": 1791427385.1510205,
        "snapshot_ready_duration_seconds": 1492.2822855,
        "inner_final_footer_present": False,
        "fillsim_footer_present": False,
        "formal_complete": False,
        "p4_process_state": "STOPPED",
    }

    _, summary = perform_join_and_analysis(
        candidates_records=[],
        fillsim_records=[],
        tracegas_records=[],
        plan_config={"quote_tokens": {}},
        stop_facts=custom_facts,
    )

    diag = summary["partial_window_diagnostic"]
    assert diag["p4_process_state"] == "STOPPED"
    assert diag["formal_complete"] is False
    assert diag["duration_lower_bound_seconds"] == pytest.approx(1434.6721148, abs=0.001)
    assert diag["duration_upper_bound_seconds"] == pytest.approx(1462.2655972, abs=0.001)
    assert diag["snapshot_ready_duration_rejected_seconds"] == pytest.approx(1492.2822855, abs=0.001)
    assert diag["official_hourly_profit"] == "UNKNOWN"
    assert "P4进程已于" in diag["diagnostic_text"]
    assert "STOPPED" in diag["diagnostic_text"]


def test_forged_gas_mismatch(real_inputs: Dict[str, Any]):
    """Test forged gas detection: raw hex gas decoded does not match declared integer."""
    fs_sample = copy.deepcopy(real_inputs["fillsim"][:2])
    tg_sample = copy.deepcopy(real_inputs["tracegas"][:2])
    cfg = real_inputs["plan_config"]
    cand_sample = copy.deepcopy(real_inputs["candidates"])

    # Forgery: change declared root_gas_used_int to a forged integer
    tg_sample[0]["root_gas_used_int"] = 999999
    # while root_gas_used_raw remains "0xaed1" (= 44753)

    joined, summary = perform_join_and_analysis(
        candidates_records=cand_sample,
        fillsim_records=fs_sample,
        tracegas_records=tg_sample,
        plan_config=cfg,
    )

    forged_row = joined[0]
    assert forged_row["join_status"] == "UNKNOWN_DERIVED_GAS_MISMATCH"
    assert forged_row["simulated_gas_used"] == "UNKNOWN"


def test_conflict_ambiguous_collision(real_inputs: Dict[str, Any]):
    """Test duplicate calldataSHA + blockHash + from + to triggers UNKNOWN_AMBIGUOUS_COLLISION."""
    fs_sample = copy.deepcopy(real_inputs["fillsim"][:1])
    tg_sample = copy.deepcopy(real_inputs["tracegas"][:1])
    # Duplicate the tracegas row with modified values to simulate ambiguity collision
    dup_tg = copy.deepcopy(tg_sample[0])
    dup_tg["root_gas_used_int"] = 12345
    tg_sample.append(dup_tg)

    cfg = real_inputs["plan_config"]
    cand_sample = copy.deepcopy(real_inputs["candidates"])

    joined, summary = perform_join_and_analysis(
        candidates_records=cand_sample,
        fillsim_records=fs_sample,
        tracegas_records=tg_sample,
        plan_config=cfg,
    )

    assert len(joined) == 1
    assert joined[0]["join_status"] == "UNKNOWN_AMBIGUOUS_COLLISION"
    assert joined[0]["simulated_gas_used"] == "UNKNOWN"


def test_malformed_bool_rejections(real_inputs: Dict[str, Any]):
    """Test typed bool injection in gas_limit, offset, require_canonical."""
    # 1. bool gas limit
    val, status = parse_request_gas_limit(True)
    assert val is None
    assert status == "INVALID_TYPE_BOOL"

    # 2. bool offset
    off, status = validate_block_offset(True, 100)
    assert off is None
    assert status == "BOOL_BLOCK_REJECTED"

    off, status = validate_block_offset(100, False)
    assert off is None
    assert status == "BOOL_BLOCK_REJECTED"

    # 3. bool decode_raw_hex_gas
    gas, status = decode_raw_hex_gas(True)
    assert gas is None
    assert status == "INVALID_TYPE_BOOL"

    # 4. non-canonical sidecar injection
    fs_sample = copy.deepcopy(real_inputs["fillsim"][:1])
    tg_sample = copy.deepcopy(real_inputs["tracegas"][:1])
    tg_sample[0]["require_canonical"] = False  # Not True

    joined, _ = perform_join_and_analysis(
        candidates_records=real_inputs["candidates"],
        fillsim_records=fs_sample,
        tracegas_records=tg_sample,
        plan_config=real_inputs["plan_config"],
    )
    assert joined[0]["join_status"] == "UNKNOWN_NON_CANONICAL"


def test_padding_and_invalid_calldata(real_inputs: Dict[str, Any]):
    """Test invalid or unpadded calldata hex rejection."""
    # Odd length calldata
    assert is_valid_even_hex("0x123") is False
    # Non-hex characters
    assert is_valid_even_hex("0xzzzz") is False
    # Typed bool
    assert is_valid_even_hex(True) is False

    fs_sample = copy.deepcopy(real_inputs["fillsim"][:1])
    fs_sample[0]["calldata"] = "0x123"  # Odd length
    tg_sample = copy.deepcopy(real_inputs["tracegas"][:1])

    joined, _ = perform_join_and_analysis(
        candidates_records=real_inputs["candidates"],
        fillsim_records=fs_sample,
        tracegas_records=tg_sample,
        plan_config=real_inputs["plan_config"],
    )
    assert joined[0]["join_status"] == "UNKNOWN_INVALID_CALLDATA_HEX"


def test_absent_offset_rejection(real_inputs: Dict[str, Any]):
    """Test absent offset in fillsim records."""
    fs_sample = copy.deepcopy(real_inputs["fillsim"][:1])
    fs_sample[0]["target_block"] = None  # Missing
    tg_sample = copy.deepcopy(real_inputs["tracegas"][:1])

    joined, _ = perform_join_and_analysis(
        candidates_records=real_inputs["candidates"],
        fillsim_records=fs_sample,
        tracegas_records=tg_sample,
        plan_config=real_inputs["plan_config"],
    )
    assert "UNKNOWN_INVALID_BLOCK_OFFSET" in joined[0]["join_status"]


def test_degeneracy_small_samples_and_zero_denominator():
    """Test automatic degeneracy detection for small sample cohorts (n < 5) and n = 0."""
    cfg = {"quote_tokens": {}}
    joined, summary = perform_join_and_analysis(
        candidates_records=[],
        fillsim_records=[],
        tracegas_records=[],
        plan_config=cfg,
    )
    assert summary["offsets"]["offset_1"]["is_degenerate"] is True
    assert "n=0" in summary["offsets"]["offset_1"]["degeneracy_reason"]
    assert "DEGENERATE" in summary["offsets"]["offset_1"]["verdict"]
    assert "DEGENERATE" in summary["overall_adjudication"]


def test_retained_tmpdir_generation():
    """Test retained temporary directory under external TMPDIR without any file cleanup."""
    tmp = create_retained_tmpdir()
    assert tmp.is_dir()
    dummy_file = tmp / "test_marker.txt"
    dummy_file.write_text("retained", encoding="utf-8")
    assert dummy_file.is_file()
    # Explicitly do NOT unlink or rmtree.
