"""Tests for T005 New Strategy Classes Candidate Triage.

Verifies:
1. Flashloan is not liquidation (Morpho flashloan event does not trigger LENDING_LIQUIDATION).
2. Unknown pool is not newpool (unrecognized pool without initialization event is not NEW_POOL_PROXIMITY).
3. Missing rate is not LST arb (LST swap without conversion rate evidence is UNOBSERVED).
4. Fee/protocol metadata needed (same-tokenpair requires cross-protocol or explicit fee metadata).
5. Overlapping positive rows are not inflated (union counted once with explicit overlap accounting).
6. Degeneracy handling (n < min_sample or zero denominator excluded from overall conclusive verdict).
7. Dynamic verdict assembly (verdict flips with numeric changes without hardcoded text).
8. Strict validation status filtering (CONFIRMED_SINK_CONTRACT never additive).
9. Null cost => unknown net, no fake dollars/h.
"""

import json
from pathlib import Path
from typing import List

import pytest

from tools.chain_census.t005_newclasses import (
    CATEGORY_NAMES,
    DecodedEvent,
    IncumbentRow,
    MORPHO_BLUE_ADDRESS,
    MORPHO_FLASHLOAN_TOPIC,
    LIQUIDATION_TOPICS,
    POOL_INITIALIZATION_TOPICS,
    assemble_category_verdict,
    compute_file_sha256,
    load_basis_data,
    run_triage,
    triage_incumbent_row,
)


def _make_dummy_incumbent(
    tx_hash: str = "0x1111",
    status: str = "CONFIRMED",
    gross: float = 20.0,
    gas: float | None = None,
    net: float | None = None,
    pools: List[str] | None = None,
    tokens: List[str] | None = None,
    venue_combo: str = "v3",
    all_legs_in_watchlist: bool = True,
    swap_count: int = 2,
    block_number: int = 1000,
    pool_details: list | None = None,
) -> IncumbentRow:
    return IncumbentRow(
        segment="seg1",
        tx_hash=tx_hash,
        block_number=block_number,
        transaction_index=1,
        invoker_from="0xuser",
        invoker_to="0xbot",
        swap_count=swap_count,
        pools=pools or ["0xpoola", "0xpoolb"],
        tokens=tokens or ["0xtokena", "0xtokenb"],
        cycle_token="0xtokena",
        validation_status=status,
        confirmed_gross_usd=gross,
        gas_usd=gas,
        net_usd=net,
        touches_hooked=False,
        venue_combo=venue_combo,
        all_legs_in_watchlist=all_legs_in_watchlist,
        linked_episodes=None,
        pool_details=pool_details,
    )


def test_flashloan_not_liquidation():
    """Verify Morpho flashloan event does not falsely classify as lending liquidation."""
    row = _make_dummy_incumbent(tx_hash="0xflash")

    # Event 1: Morpho FlashLoan event
    flash_ev = DecodedEvent(
        tx_hash="0xflash",
        block_number=1000,
        log_index=1,
        event_type="FLASHLOAN",
        contract_address=MORPHO_BLUE_ADDRESS,
        topics=[MORPHO_FLASHLOAN_TOPIC],
        data="0x",
        decoded={"caller": "0xuser", "assets": 1000000},
    )

    events_by_tx = {"0xflash": [flash_ev]}
    matches = triage_incumbent_row(
        row=row,
        events_by_tx=events_by_tx,
        new_pool_inits={},
        conversion_rate_evidence=set(),
    )
    # Must NOT classify as LENDING_LIQUIDATION
    assert "LENDING_LIQUIDATION" not in matches, "Morpho flashloan must NOT be inferred as liquidation"

    # Event 2: Actual Morpho Liquidate event
    liq_topic = list(LIQUIDATION_TOPICS)[0]
    liq_ev = DecodedEvent(
        tx_hash="0xflash",
        block_number=1000,
        log_index=2,
        event_type="LIQUIDATION",
        contract_address=MORPHO_BLUE_ADDRESS,
        topics=[liq_topic],
        data="0x",
        decoded={"liquidator": "0xuser", "seizedAssets": 5000},
    )
    events_by_tx_liq = {"0xflash": [liq_ev]}
    matches_liq = triage_incumbent_row(
        row=row,
        events_by_tx=events_by_tx_liq,
        new_pool_inits={},
        conversion_rate_evidence=set(),
    )
    assert "LENDING_LIQUIDATION" in matches_liq
    assert matches_liq["LENDING_LIQUIDATION"]["matched"] is True


def test_unknown_pool_not_newpool():
    """Verify unknown pool without initialization event/age is not classified as newpool."""
    # Pool is outside watchlist and unknown, but no initialization event exists
    row = _make_dummy_incumbent(
        tx_hash="0xunknown",
        pools=["0xunknown_pool_123", "0xknown_pool_456"],
        all_legs_in_watchlist=False,
    )

    matches = triage_incumbent_row(
        row=row,
        events_by_tx={},
        new_pool_inits={},  # No supplied initialization event
        conversion_rate_evidence=set(),
    )
    # Must NOT classify as NEW_POOL_PROXIMITY
    assert "NEW_POOL_PROXIMITY" not in matches, "Unknown pool must NOT be inferred as newpool without init event"

    # Now provide supplied initialization event for 0xunknown_pool_123 at block 950 (tx at block 1000, delta=50)
    matches_with_init = triage_incumbent_row(
        row=row,
        events_by_tx={},
        new_pool_inits={"0xunknown_pool_123": 950},
        conversion_rate_evidence=set(),
        new_pool_blocks_window=100,
    )
    assert "NEW_POOL_PROXIMITY" in matches_with_init
    assert matches_with_init["NEW_POOL_PROXIMITY"]["matched"] is True


def test_missing_rate_not_lst_arb():
    """Verify LST swaps without conversion rate evidence are not classified as LST arb."""
    # wstETH address: 0x5979d7b546e38e414f7e9822514be443a4800529
    wsteth = "0x5979d7b546e38e414f7e9822514be443a4800529"
    weth = "0x82af49447d8a07e3bd95bd0d56f35241523fbab1"
    row = _make_dummy_incumbent(
        tx_hash="0xlstart",
        tokens=[wsteth, weth],
    )

    # Without conversion rate evidence
    matches = triage_incumbent_row(
        row=row,
        events_by_tx={},
        new_pool_inits={},
        conversion_rate_evidence=set(),
    )
    assert "WRAPPERS_LST_DEVIATION" not in matches, "Missing rate must NOT be inferred as LST arb"

    # With conversion rate evidence
    matches_with_rate = triage_incumbent_row(
        row=row,
        events_by_tx={},
        new_pool_inits={},
        conversion_rate_evidence={"0xlstart"},
    )
    assert "WRAPPERS_LST_DEVIATION" in matches_with_rate
    assert matches_with_rate["WRAPPERS_LST_DEVIATION"]["matched"] is True


def test_fee_protocol_metadata_needed():
    """Verify same-tokenpair requires cross-protocol or explicit fee metadata."""
    # Case A: Same venue combo 'v3' without pool_details -> fee unknown -> cannot claim diff fee
    row_no_meta = _make_dummy_incumbent(
        tx_hash="0xsamevenue",
        venue_combo="v3",
        pool_details=None,
    )
    matches_a = triage_incumbent_row(
        row=row_no_meta,
        events_by_tx={},
        new_pool_inits={},
        conversion_rate_evidence=set(),
    )
    assert "SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL" not in matches_a

    # Case B: Cross-protocol in venue_combo
    row_cross = _make_dummy_incumbent(
        tx_hash="0xcross",
        venue_combo="v3+v4",
    )
    matches_b = triage_incumbent_row(
        row=row_cross,
        events_by_tx={},
        new_pool_inits={},
        conversion_rate_evidence=set(),
    )
    assert "SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL" in matches_b

    # Case C: Same venue, but explicit pool_details with different fee tiers (500 vs 3000)
    row_diff_fee = _make_dummy_incumbent(
        tx_hash="0xdifffee",
        venue_combo="v3",
        pool_details=[{"address": "0xpoola", "fee": 500}, {"address": "0xpoolb", "fee": 3000}],
    )
    matches_c = triage_incumbent_row(
        row=row_diff_fee,
        events_by_tx={},
        new_pool_inits={},
        conversion_rate_evidence=set(),
    )
    assert "SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL" in matches_c


def test_overlapping_positive_rows_not_inflated():
    """Verify overlapping positive rows are counted once in union total."""
    # Row qualifies for both OUTSIDE_WHITELIST_LARGE_SWAP and SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL
    row_overlap = _make_dummy_incumbent(
        tx_hash="0xoverlap",
        gross=50.0,
        gas=2.0,
        net=48.0,
        all_legs_in_watchlist=False,
        venue_combo="v3+v4",
    )

    metadata = {
        "segment_windows": {"seg1": {"window_seconds": 3600.0}},
        "input_file": "test",
        "input_sha256": "0xhash",
    }

    result = run_triage(
        metadata=metadata,
        incumbents=[row_overlap],
        events=[],
        large_swap_threshold_usd=10.0,
        min_sample_n=1,  # n=1 allows evaluation in test
    )

    per_cat = result["per_category"]
    union = result["union_realized"]

    # Both individual categories matched the row
    assert per_cat["OUTSIDE_WHITELIST_LARGE_SWAP"]["proven_count"] == 1
    assert per_cat["SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL"]["proven_count"] == 1

    # Individual gross sum is 50.0 + 50.0 = 100.0
    assert union["sum_individual_counts"] == 2
    # Union count is strictly 1, NOT 2
    assert union["union_proven_count"] == 1
    assert union["overlap_count"] == 1
    # Union gross is strictly 50.0, NOT 100.0
    assert union["union_confirmed_gross_usd"] == 50.0
    assert union["overlap_gross_usd"] == 50.0


def test_degenerate_handling_and_exclusion():
    """Verify small sample size or zero denominator triggers DEGENERATE and exclusion."""
    # When n < min_sample_n (e.g. n=2 < 5), category is DEGENERATE
    rows = [
        _make_dummy_incumbent(tx_hash="0x1", all_legs_in_watchlist=False, gross=15.0),
        _make_dummy_incumbent(tx_hash="0x2", all_legs_in_watchlist=False, gross=25.0),
    ]
    metadata = {
        "segment_windows": {"seg1": {"window_seconds": 3600.0}},
        "input_file": "test",
        "input_sha256": "0xhash",
    }
    result = run_triage(
        metadata=metadata,
        incumbents=rows,
        events=[],
        min_sample_n=5,
    )

    cat_verdict = result["per_category"]["OUTSIDE_WHITELIST_LARGE_SWAP"]["verdict"]
    assert cat_verdict["status"] == "DEGENERATE"
    assert cat_verdict["is_degenerate"] is True
    assert "OUTSIDE_WHITELIST_LARGE_SWAP" in result["overall_verdict"]["degenerate_categories"]
    assert "OUTSIDE_WHITELIST_LARGE_SWAP" not in result["overall_verdict"]["conclusive_categories"]


def test_dynamic_verdict_reversal():
    """Verify verdict text and status flip with data without hardcoded phrases."""
    v_positive = assemble_category_verdict(
        category_name="TEST_CAT",
        n=10,
        min_sample_n=5,
        gross_usd=100.0,
        gross_rate_per_hour=25.0,
        net_usd=80.0,
        net_rate_per_hour=20.0,
        window_hours=4.0,
    )
    assert v_positive["status"] == "POSITIVE"
    assert "判定状态=POSITIVE" in v_positive["verdict_text"]
    assert "确认毛利=100.0000 USD" in v_positive["verdict_text"]

    v_negative = assemble_category_verdict(
        category_name="TEST_CAT",
        n=10,
        min_sample_n=5,
        gross_usd=0.0,
        gross_rate_per_hour=0.0,
        net_usd=0.0,
        net_rate_per_hour=0.0,
        window_hours=4.0,
    )
    assert v_negative["status"] == "NEGATIVE"
    assert "判定状态=NEGATIVE" in v_negative["verdict_text"]
    assert "确认毛利=0.0000 USD" in v_negative["verdict_text"]


def test_strict_validation_status_filtering():
    """Verify CONFIRMED_SINK_CONTRACT is never additive and strictly filtered out."""
    rows = [
        _make_dummy_incumbent(tx_hash="0xvalid1", status="CONFIRMED", gross=10.0),
        _make_dummy_incumbent(tx_hash="0xvalid2", status="CONFIRMED_SINK", gross=15.0),
        _make_dummy_incumbent(tx_hash="0xsink_contract", status="CONFIRMED_SINK_CONTRACT", gross=50.0),
        _make_dummy_incumbent(tx_hash="0xambiguous", status="AMBIGUOUS", gross=30.0),
    ]
    metadata = {
        "segment_windows": {"seg1": {"window_seconds": 3600.0}},
        "input_file": "test",
        "input_sha256": "0xhash",
    }
    result = run_triage(
        metadata=metadata,
        incumbents=rows,
        events=[],
        min_sample_n=1,
    )

    # Only valid1 and valid2 are proven
    assert result["input_stats"]["total_incumbents"] == 4
    assert result["input_stats"]["proven_incumbents"] == 2
    assert result["input_stats"]["excluded_unconfirmed"] == 2


def test_null_cost_unknown_net_rate():
    """Verify null cost produces unknown net and avoids fake $/h."""
    v_null_gas = assemble_category_verdict(
        category_name="TEST_CAT",
        n=10,
        min_sample_n=5,
        gross_usd=50.0,
        gross_rate_per_hour=12.5,
        net_usd=None,
        net_rate_per_hour=None,
        window_hours=4.0,
    )
    assert "无法折算，原因是 gas_usd 缺失/未关联，不能虚构净利润速率" in v_null_gas["verdict_text"]


def test_basis_jsonl_schema_compatibility():
    """Verify loading and parsing of T005_basis.jsonl compliant format."""
    fixture_dir = Path("scratch")
    fixture_dir.mkdir(exist_ok=True)
    fixture_path = fixture_dir / "test_fixture_basis.jsonl"

    meta_row = {
        "type": "metadata",
        "segment_windows": {
            "seg1": {
                "from_block": 81709409,
                "to_block": 81850663,
                "blocks": 141255,
                "window_seconds": 14400.0,
            }
        },
        "source_sha256": "0xtestsha",
    }
    inc_row = {
        "type": "incumbent",
        "segment": "seg1",
        "tx_hash": "0xtesttx",
        "block_number": 81709500,
        "transaction_index": 5,
        "invoker_from": "0xuser",
        "invoker_to": "0xbot",
        "swap_count": 2,
        "pools": ["0xpool1", "0xpool2"],
        "tokens": ["0xtoken1", "0xtoken2"],
        "cycle_token": "0xtoken1",
        "validation_status": "CONFIRMED",
        "confirmed_gross_usd": 12.5,
        "gas_usd": 0.5,
        "net_usd": 12.0,
        "touches_hooked": False,
        "venue_combo": "v3+v4",
        "all_legs_in_watchlist": True,
        "linked_episodes": {"lag_blocks": 1},
        "pool_details": None,
    }

    with open(fixture_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta_row) + "\n")
        f.write(json.dumps(inc_row) + "\n")

    metadata, rows = load_basis_data(fixture_path)
    assert metadata["source_sha256"] == "0xtestsha"
    assert "seg1" in metadata["segment_windows"]
    assert len(rows) == 1
    assert rows[0].tx_hash == "0xtesttx"
    assert rows[0].confirmed_gross_usd == 12.5
    assert rows[0].net_usd == 12.0
    assert rows[0].venue_combo == "v3+v4"
