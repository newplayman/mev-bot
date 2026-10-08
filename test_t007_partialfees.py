#!/usr/bin/env python3
"""
Unit tests for T007k Partial Fees Analyzer Tool.
Enforces:
- Retaining fixtures under external TMPDIR (no unlink/rm/rmtree/TemporaryDirectory cleanup);
- Full real-evidence all-rows analysis (156 candidates, 104 fillsim, 104 tracegas);
- Forged gas detection;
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
    classify_size_cohort,
    decode_raw_hex_gas,
    is_valid_even_hex,
    is_valid_hex_address,
    parse_request_gas_limit,
    perform_join_and_analysis,
    read_jsonl_records,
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
    assert summary["schema"] == "t007k_partialfees_summary_v1"

    # Both offsets have 52 rows and 100% match
    off1 = summary["offsets"]["offset_1"]
    off2 = summary["offsets"]["offset_2"]

    assert off1["total_candidates"] == 52
    assert off1["matched_count"] == 52
    assert off1["executed_count"] == 40
    assert off1["skipped_count"] == 12
    assert off1["executed_profit_usd_sum"] == pytest.approx(598.3199, abs=0.01)

    assert off2["total_candidates"] == 52
    assert off2["matched_count"] == 52
    assert off2["executed_count"] == 31
    assert off2["skipped_count"] == 21
    assert off2["executed_profit_usd_sum"] == pytest.approx(73.1540, abs=0.01)

    # 10,000 USD cohort in both offsets has n=3 < 5, must be marked DEGENERATE
    assert off1["cohort_breakdown"]["10000_usd"]["is_degenerate"] is True
    assert "n=3 < 5" in off1["cohort_breakdown"]["10000_usd"]["degeneracy_reason"]
    assert off2["cohort_breakdown"]["10000_usd"]["is_degenerate"] is True

    # 25 USD cohort has n=23 >= 5, not degenerate
    assert off1["cohort_breakdown"]["25_usd"]["is_degenerate"] is False

    # Target block + token pair conflicts
    conflicts = summary["target_pair_conflicts"]
    assert conflicts["unique_target_pair_combinations"] == 76
    assert conflicts["conflict_groups_count"] == 28
    assert conflicts["single_opportunity_groups"] == 48

    # Partial window diagnostics
    diag = summary["partial_window_diagnostic"]
    assert diag["is_partial_window"] is True
    assert diag["crossfile_atomic"] is False
    assert diag["elapsed_seconds"] == pytest.approx(1492.282, abs=0.01)
    assert "PARTIAL条件诊断" in diag["diagnostic_text"]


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
    # Empty rows -> degenerate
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
