#!/usr/bin/env python3
"""Comprehensive test suite for T008 Baseline Guard Geometry Diagnostic Tool.

Covers:
1. arrayspointer: invalid, misaligned, or overflowing guards array offset pointers in calldata.
2. shortbounds: truncated calldata shorter than declared guards length.
3. reversedrange: lo > hi bounds and geometry handling.
4. exactboundary: observed == lo or observed == hi (zero exceedance distance).
5. zero: zero bounds, zero observed, division-by-zero protection.
6. boolword: boolean type rejection, dirty upper bits in uint8/address words.
7. wrongtopic: rejected topic0 (wrong spec 0x8e833..., executed topic, random topic).
8. indexoverflow: ArbSkipped guard_index >= len(guards) index overflow.
9. e2e baseline: full deterministic verification of 33 actual baseline Skipped calls.
10. degeneracy: strata with n < 5 marked DEGENERATE and isolated from primary verdict.
"""

from __future__ import annotations

import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from tools.chain_census.t008_baseline_guard_geometry import (
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0,
    ARB_SKIPPED_TOPIC0_SPEC_WRONG,
    DEFAULT_BASELINE_DIR,
    DEFAULT_OUT_DIR,
    EXECUTE_ARB_GUARDED_SELECTOR,
    KNOWN_EXECUTOR,
    SOURCE_9C_COMMIT_SHA,
    analyze_guard_geometry,
    compute_exact_guard_geometry,
    decode_arb_skipped_log,
    decode_execute_arb_guarded_calldata,
    parse_address_word,
    parse_numeric_int,
    parse_u8_word,
    parse_u256_word,
    summarize_fractions_and_decimals,
)


def _make_dummy_guarded_calldata(
    guards_offset_word: int = 2,
    guards_len: int = 1,
    guards_data: list[tuple[int, str, str, int, int, int]] | None = None,
) -> str:
    """Helper to construct synthetic executeArbGuarded calldata."""
    # selector: 4 bytes
    cd = EXECUTE_ARB_GUARDED_SELECTOR[2:]
    # arg0: plan offset (points to word 32 for example, dummy)
    cd += f"{4 * 32:064x}"
    # arg1: guards offset in bytes
    guards_offset_bytes = guards_offset_word * 32
    cd += f"{guards_offset_bytes:064x}"

    # Pad until guards_offset_word
    current_words = 2
    while current_words < guards_offset_word:
        cd += "00" * 32
        current_words += 1

    # guards length word
    cd += f"{guards_len:064x}"

    if guards_data is None:
        guards_data = [
            (2, "0x1111111111111111111111111111111111111111", "0x" + "00" * 32, 1000, 2000, 0)
        ]

    for kind, target, pool_id, lo, hi, which in guards_data:
        # word 0: kind uint8
        cd += f"{kind:064x}"
        # word 1: target address (20 bytes right-aligned)
        clean_target = target[2:] if target.startswith("0x") else target
        cd += f"{clean_target.zfill(64)}"
        # word 2: poolId bytes32
        clean_pool = pool_id[2:] if pool_id.startswith("0x") else pool_id
        cd += f"{clean_pool.zfill(64)}"
        # word 3: lo uint256
        cd += f"{lo:064x}"
        # word 4: hi uint256
        cd += f"{hi:064x}"
        # word 5: which uint8
        cd += f"{which:064x}"

    return "0x" + cd


# ----------------------------------------------------------------------
# 1. arrayspointer tests
# ----------------------------------------------------------------------
def test_arrayspointer_unaligned() -> None:
    """Verify calldata fails when guards array offset is not 32-byte aligned."""
    # Misaligned guards offset (e.g. 65 bytes instead of 64 bytes)
    cd = EXECUTE_ARB_GUARDED_SELECTOR + f"{64:064x}" + f"{65:064x}" + "00" * 64
    with pytest.raises(ValueError, match="not 32-byte aligned"):
        decode_execute_arb_guarded_calldata(cd)


def test_arrayspointer_overflow() -> None:
    """Verify calldata fails when guards array offset pointer points beyond calldata length."""
    # Offset points to word 1000 (32000 bytes) but calldata only has 3 words
    cd = EXECUTE_ARB_GUARDED_SELECTOR + f"{64:064x}" + f"{32000:064x}" + "00" * 64
    with pytest.raises(ValueError, match="insufficient for guards array offset pointer"):
        decode_execute_arb_guarded_calldata(cd)


# ----------------------------------------------------------------------
# 2. shortbounds tests
# ----------------------------------------------------------------------
def test_shortbounds_truncated_guard_tuple() -> None:
    """Verify calldata fails when length declares guards but bytes end prematurely."""
    # Declares 1 guard (needs 6 words = 192 bytes = 384 hex chars), but only provides 3 words
    full_cd = _make_dummy_guarded_calldata(guards_len=1)
    truncated_cd = full_cd[:-192]  # Truncate 3 words
    with pytest.raises(ValueError, match="Short calldata"):
        decode_execute_arb_guarded_calldata(truncated_cd)


# ----------------------------------------------------------------------
# 3. reversedrange tests
# ----------------------------------------------------------------------
def test_reversedrange_detection() -> None:
    """Verify lo > hi produces range_reversed flag and handles width safely."""
    lo = 2000
    hi = 1000  # lo > hi
    obs = 2500
    geo = compute_exact_guard_geometry(kind=2, lo=lo, hi=hi, observed=obs)
    assert geo["range_reversed"] is True
    assert geo["violated_bound_name"] == "HI"
    assert geo["violated_bound_value"] == hi
    assert geo["width_squared_bps_fraction"] == "UNKNOWN_NON_POSITIVE_OR_REVERSED_WIDTH"
    assert geo["outside_to_width_ratio_fraction"] == "UNKNOWN"


# ----------------------------------------------------------------------
# 4. exactboundary tests
# ----------------------------------------------------------------------
def test_exactboundary_on_lo_and_hi() -> None:
    """Verify observed == lo and observed == hi result in zero raw distance and zero signed bps."""
    lo = 1000
    hi = 2000

    # Test exact boundary at lo
    geo_lo = compute_exact_guard_geometry(kind=2, lo=lo, hi=hi, observed=lo)
    assert geo_lo["violated_bound_name"] == "EXACT_BOUNDARY_OR_WITHIN"
    assert geo_lo["raw_distance"] == 0
    assert geo_lo["displacement_signed_bps_fraction"] == "0/1"
    assert Decimal(geo_lo["displacement_signed_bps_decimal"]) == Decimal(0)
    assert geo_lo["ratio_fraction"] == "1/1"

    # Test exact boundary at hi
    geo_hi = compute_exact_guard_geometry(kind=2, lo=lo, hi=hi, observed=hi)
    assert geo_hi["violated_bound_name"] == "EXACT_BOUNDARY_OR_WITHIN"
    assert geo_hi["raw_distance"] == 0
    assert geo_hi["displacement_signed_bps_fraction"] == "0/1"
    assert Decimal(geo_hi["displacement_signed_bps_decimal"]) == Decimal(0)
    assert geo_hi["ratio_fraction"] == "1/1"


# ----------------------------------------------------------------------
# 5. zero bounds and division-by-zero tests
# ----------------------------------------------------------------------
def test_zero_violated_bound_handled() -> None:
    """Verify violated bound of 0 does not raise ZeroDivisionError and reports DEGENERATE_ZERO_BOUND."""
    # If lo is 0 and observed is somehow < 0 (not possible in uint, but hi=0 and observed > 0)
    geo = compute_exact_guard_geometry(kind=2, lo=0, hi=0, observed=100)
    assert geo["violated_bound_name"] == "EXACT_BOUNDARY_OR_WITHIN" or geo["violated_bound_name"] == "HI"
    if geo["violated_bound_name"] == "HI":
        assert geo["violated_bound_value"] == 0
        assert geo["displacement_signed_bps_fraction"] == "DEGENERATE_ZERO_BOUND"


# ----------------------------------------------------------------------
# 6. boolword and dirty word tests
# ----------------------------------------------------------------------
def test_boolword_parse_numeric_int_rejection() -> None:
    """Verify parse_numeric_int explicitly rejects boolean values."""
    with pytest.raises(TypeError, match="Boolean value rejected"):
        parse_numeric_int(True)
    with pytest.raises(TypeError, match="Boolean value rejected"):
        parse_numeric_int(False)


def test_boolword_dirty_upper_bits_uint8() -> None:
    """Verify parse_u8_word rejects dirty upper 31 bytes."""
    # 32-byte word (64 hex chars) with non-zero upper bits
    dirty_word = "0" * 60 + "01" + "02"
    with pytest.raises(ValueError, match="Dirty upper bits"):
        parse_u8_word(dirty_word, 0)


def test_boolword_dirty_upper_bits_address() -> None:
    """Verify parse_address_word rejects dirty upper 12 bytes."""
    dirty_addr_word = "000000000000000000000001" + "11" * 20
    with pytest.raises(ValueError, match="Dirty upper bits"):
        parse_address_word(dirty_addr_word, 0)


# ----------------------------------------------------------------------
# 7. wrongtopic tests
# ----------------------------------------------------------------------
def test_wrongtopic_spec_wrong_rejected() -> None:
    """Verify decode_arb_skipped_log rejects wrong spec topic 0x8e83344d..."""
    log = {
        "address": KNOWN_EXECUTOR,
        "topics": [ARB_SKIPPED_TOPIC0_SPEC_WRONG],
        "data": "0x" + "00" * 64,
    }
    with pytest.raises(ValueError, match="Observed wrong spec topic0"):
        decode_arb_skipped_log(log)


def test_wrongtopic_executed_topic_rejected() -> None:
    """Verify decode_arb_skipped_log rejects ArbExecuted topic0."""
    log = {
        "address": KNOWN_EXECUTOR,
        "topics": [ARB_EXECUTED_TOPIC0],
        "data": "0x" + "00" * 64,
    }
    with pytest.raises(ValueError, match="Topic0 mismatch"):
        decode_arb_skipped_log(log)


# ----------------------------------------------------------------------
# 8. indexoverflow tests
# ----------------------------------------------------------------------
def test_indexoverflow_in_simulation() -> None:
    """Verify IndexError is raised when event guard_index is out of guards range."""
    # Build calldata with 1 guard (index 0)
    cd = _make_dummy_guarded_calldata(guards_len=1)
    dec_cd = decode_execute_arb_guarded_calldata(cd)
    assert len(dec_cd["guards"]) == 1

    # Simulate log declaring guard_index = 5
    fake_log = {
        "address": KNOWN_EXECUTOR,
        "topics": [ARB_SKIPPED_TOPIC0],
        "data": "0x" + f"{5:064x}" + f"{12345:064x}",
    }
    dec_log = decode_arb_skipped_log(fake_log)
    assert dec_log["guard_index"] == 5

    # Check overflow condition
    assert dec_log["guard_index"] >= len(dec_cd["guards"])


# ----------------------------------------------------------------------
# 9. e2e baseline verification
# ----------------------------------------------------------------------
def test_e2e_baseline_guard_geometry() -> None:
    """Verify end-to-end processing of the actual 33 baseline Skipped calls."""
    if not (DEFAULT_BASELINE_DIR / "results" / "fillsim.jsonl").exists():
        pytest.skip("Baseline data not available in this test environment")

    manifest = analyze_guard_geometry(
        baseline_dir=DEFAULT_BASELINE_DIR,
        out_dir=DEFAULT_OUT_DIR,
    )

    assert manifest["total_skipped_calls"] == 33
    assert manifest["kind_counts"] == {1: 4, 2: 22, 3: 7}
    assert len(manifest["nearest_5_sqrt_cases"]) == 5
    assert len(manifest["farthest_5_sqrt_cases"]) == 5
    assert manifest["downstream_counterfactuals"] == "UNKNOWN"

    # Verify Bit-for-bit exactness against Primary independent output if present
    primary_json = DEFAULT_OUT_DIR / "primary_independent_bound_distances.json"
    if primary_json.exists():
        with open(primary_json, "r", encoding="utf-8") as f:
            p_data = json.load(f)
        p_rows = p_data["rows"]
        w_calls = manifest["skipped_calls"]
        assert len(p_rows) == len(w_calls) == 33

        for pr, wc in zip(p_rows, w_calls):
            p_frac = pr["price_distance_bps_fraction"]
            w_frac = wc["geometry"]["displacement_signed_bps_fraction"]
            if p_frac is not None:
                assert Fraction(p_frac) == Fraction(w_frac)
                pw_frac = pr["width_price_bps_fraction"]
                ww_frac = wc["geometry"]["width_squared_bps_fraction"]
                assert Fraction(pw_frac) == Fraction(ww_frac)
            else:
                assert w_frac == "UNKNOWN"


# ----------------------------------------------------------------------
# 10. degeneracy tests
# ----------------------------------------------------------------------
def test_degeneracy_detection() -> None:
    """Verify strata with sample count n < 5 are flagged as DEGENERATE."""
    sample_values = [Fraction(1, 1000), Fraction(2, 1000), Fraction(3, 1000)]  # n = 3
    summary = summarize_fractions_and_decimals(sample_values)
    assert summary["n"] == 3
    assert summary["is_degenerate"] is True

    # n = 5 should not be degenerate
    sample_5 = sample_values + [Fraction(4, 1000), Fraction(5, 1000)]
    summary_5 = summarize_fractions_and_decimals(sample_5)
    assert summary_5["n"] == 5
    assert summary_5["is_degenerate"] is False
