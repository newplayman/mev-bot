#!/usr/bin/env python3
"""Comprehensive unit test suite for T007t Same Block Guards tool.

Verifies:
1. Strict 9c ABI parsing and dirty padding / alignment rejection.
2. ArbSkipped and ArbExecuted event log decoding (including topic0 compatibility).
3. Exact same target block & hash clustering on real fillsim evidence.
4. Independent verification of the concrete case: Seq 2 vs Seq 3 @ Target 82970171.
5. Exact count of the 9 E->S candidates and filtering to the 1 same-route & amount case.
6. Counterexamples detection (different amounts, different routes, S->S pairs, RPC flags).
7. Small sample degeneracy flagging (n < 5 marked DEGENERATE and excluded from general verdict).
8. Dynamic verdict generation without hardcoded conclusion sentences.
"""

import json
import pytest
from decimal import Decimal
from pathlib import Path

from tools.chain_census.t007_same_block_guards import (
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0_LOG,
    ARB_SKIPPED_TOPIC0_SPEC,
    DEFAULT_BASELINE_DIR,
    DEFAULT_E_TO_S_PATH,
    DEFAULT_PLAN_CONFIG,
    DEFAULT_ROUTER_COHORTS_PATH,
    EXECUTE_ARB_GUARDED_SELECTOR,
    KNOWN_EXECUTOR,
    POOL_MANAGER_ADDR,
    SOURCE_9C_SHA,
    SOURCE_RH_PLAN_ABI_SHA,
    SOURCE_RH_PLAN_RANGE_GUARD_SHA,
    SOURCE_RH_SIGNER_ABI_SHA,
    analyze_same_block_guards,
    decode_arb_executed_log,
    decode_arb_skipped_log,
    decode_execute_arb_guarded,
    generate_markdown_report,
    parse_address_word,
    parse_bytes32_word,
    parse_u8_word,
    parse_u256_word,
)


def test_abi_source_hashes():
    """Verify source 9c constant SHAs match specification."""
    assert SOURCE_9C_SHA == "9c6884f0f1c923ffa84c197da8913b9856125939"
    assert (
        SOURCE_RH_PLAN_ABI_SHA
        == "8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344"
    )
    assert (
        SOURCE_RH_PLAN_RANGE_GUARD_SHA
        == "2e47204b7abad152afc90a659e81c3a3b2b08ab214f56ede82782987472994aa"
    )
    assert (
        SOURCE_RH_SIGNER_ABI_SHA
        == "09ea633f613b62ad3236b74521267a6df81a978d0beb742cb99bac7e24211326"
    )


def test_word_parsers_strict_clean_and_dirty_rejection():
    """Verify word parsers enforce 0-padding and correct bit extraction."""
    # Clean uint8
    clean_u8 = "0" * 62 + "05"
    assert parse_u8_word(clean_u8, 0) == 5

    # Dirty uint8 (upper bit non-zero)
    dirty_u8 = "1" + "0" * 61 + "05"
    with pytest.raises(ValueError, match="Dirty upper bits"):
        parse_u8_word(dirty_u8, 0)

    # Clean address
    addr_hex = "1234567890abcdef1234567890abcdef12345678"
    clean_addr = "0" * 24 + addr_hex
    assert parse_address_word(clean_addr, 0) == f"0x{addr_hex}"

    # Dirty address
    dirty_addr = "0" * 23 + "1" + addr_hex
    with pytest.raises(ValueError, match="Dirty upper bits"):
        parse_address_word(dirty_addr, 0)

    # u256
    val_hex = "0" * 60 + "ffff"
    assert parse_u256_word(val_hex, 0) == 0xFFFF


def test_decode_calldata_invalid_selector():
    """Verify calldata decoder rejects invalid selector."""
    res = decode_execute_arb_guarded("0x12345678" + "00" * 64)
    assert not res["ok"]
    assert "Selector mismatch" in res["error"]


def test_decode_calldata_unaligned_body():
    """Verify calldata decoder rejects non-32-byte aligned calldata."""
    res = decode_execute_arb_guarded(EXECUTE_ARB_GUARDED_SELECTOR + "00" * 31)
    assert not res["ok"]
    assert "not 32-byte aligned" in res["error"]


def test_decode_arb_skipped_log_both_topics():
    """Verify ArbSkipped decoder accepts both observed log topic and spec topic."""
    data = "0" * 62 + "01" + "0" * 60 + "1234"
    log_real = {
        "address": KNOWN_EXECUTOR,
        "topics": [ARB_SKIPPED_TOPIC0_LOG],
        "data": "0x" + data,
    }
    res_real = decode_arb_skipped_log(log_real, KNOWN_EXECUTOR)
    assert res_real["ok"]
    assert res_real["guard_index"] == 1
    assert res_real["observed_int"] == 0x1234
    assert res_real["topic0_standard"] == "LOG_STANDARD"

    log_spec = {
        "address": KNOWN_EXECUTOR,
        "topics": [ARB_SKIPPED_TOPIC0_SPEC],
        "data": "0x" + data,
    }
    res_spec = decode_arb_skipped_log(log_spec, KNOWN_EXECUTOR)
    assert res_spec["ok"]
    assert res_spec["guard_index"] == 1
    assert res_spec["observed_int"] == 0x1234
    assert res_spec["topic0_standard"] == "SPEC_STANDARD"


def test_decode_arb_executed_log():
    """Verify ArbExecuted log decoder extracts all 4 data words and indexed addresses."""
    t_quote = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    t_base = "0x39dbed3a2bd333467115de45665cc57f813c4571"
    topic1 = "0x" + "0" * 24 + t_quote[2:]
    topic2 = "0x" + "0" * 24 + t_base[2:]
    w0 = "0" * 62 + "02"
    w1 = "0" * 48 + hex(3878511088853481472)[2:]
    w2 = "0" * 52 + hex(32736333266561)[2:]
    w3 = "0" * 50 + hex(69721301966841115)[2:]

    log = {
        "address": KNOWN_EXECUTOR,
        "topics": [ARB_EXECUTED_TOPIC0, topic1, topic2],
        "data": "0x" + w0 + w1 + w2 + w3,
    }
    res = decode_arb_executed_log(log, KNOWN_EXECUTOR)
    assert res["ok"]
    assert res["token_quote"] == t_quote
    assert res["token_base"] == t_base
    assert res["direction"] == 2
    assert res["amount_in_int"] == 3878511088853481472
    assert res["min_profit_int"] == 32736333266561
    assert res["realized_profit_raw_int"] == 69721301966841115


def test_full_census_analysis_on_live_baseline():
    """Execute end-to-end analysis on actual baseline evidence and verify all strict metrics."""
    res = analyze_same_block_guards(
        baseline_dir=DEFAULT_BASELINE_DIR,
        plan_config_path=DEFAULT_PLAN_CONFIG,
        e_to_s_path=DEFAULT_E_TO_S_PATH,
        router_cohorts_path=DEFAULT_ROUTER_COHORTS_PATH,
    )

    counts = res["simulation_counts"]
    assert counts["total_simulations"] == 104
    assert counts["unique_candidates"] == 52
    assert counts["unique_targets"] == 69
    assert counts["same_target_multi_sim_pairs"] == 35
    assert counts["all_rpc_ok"] is True
    assert counts["dirty_padding_count"] == 0

    trans = res["same_target_pair_transitions"]
    assert trans["counts"].get("E->E", 0) == 24
    assert trans["counts"].get("S->S", 0) == 3
    assert trans["counts"].get("S->E", 0) == 8
    assert trans["counts"].get("E->S", 0) == 0

    e_to_s = res["e_to_s_audit"]
    assert e_to_s["total_e_to_s_candidates"] == 9
    assert e_to_s["with_newer_e_count"] == 4
    # The crucial question: exactly 1 case has same exact route and amount
    assert e_to_s["with_newer_e_same_route_and_amount_count"] == 1
    assert e_to_s["is_matched_same_route_amount_degenerate"] is True

    # Check concrete case Seq 2 vs Seq 3 @ Target 82970171
    case = res["concrete_case_target_82970171"]
    assert case["target_block"] == 82970171
    assert (
        case["target_block_hash"]
        == "0x6ba43e399f092ae8a24fd6a0ff657541b982ef7e1ff931420cd7e0bf19d9f153"
    )
    assert case["old_seq"] == 2
    assert case["new_seq"] == 3
    assert case["same_amount"] is True
    assert case["amount_in"] == "3878511088853481472"
    assert case["direction"] == 2
    assert case["legs_identical"] is True
    assert case["min_profit_delta_wei"] == 42000000000
    assert case["deadline_new"] - case["deadline_old"] == 1
    assert case["max_block_new"] - case["max_block_old"] == 1

    # Bounds comparison
    assert case["observed_value"] == "6470111500234087404647586171487"
    assert case["observed_in_seq2_bounds"] is False
    assert case["observed_in_seq3_bounds"] is True
    assert case["seq2_breach_type"] == "BELOW_LO"
    assert case["seq2_breach_delta"] == "4101776684015877469188230715"
    assert case["seq3_realized_profit_raw"] == "69721301966841115"
    assert Decimal(case["seq3_realized_profit_eth"]) == Decimal(
        "0.069721301966841115"
    )

    # Counterexamples check
    counters = res["counterexamples"]
    assert counters["same_block_different_hash_count"] == 0
    assert counters["same_target_both_skipped_count"] == 3
    assert counters["same_target_different_amount_count"] == 13
    assert counters["same_target_different_route_count"] == 15

    # Dynamic verdict check (must not be empty, must contain key computed figures)
    verdict = res["verdict"]
    assert "DEGENERATE" in verdict
    assert "n=1 < 5" in verdict
    assert "82970171" in verdict
    assert "3878511088853481472" in verdict
    assert "0.06972130 ETH" in verdict


def test_markdown_generation():
    """Verify markdown report generation produces well-formatted Chinese report."""
    res = analyze_same_block_guards(
        baseline_dir=DEFAULT_BASELINE_DIR,
        plan_config_path=DEFAULT_PLAN_CONFIG,
        e_to_s_path=DEFAULT_E_TO_S_PATH,
        router_cohorts_path=DEFAULT_ROUTER_COHORTS_PATH,
    )
    md = generate_markdown_report(res)
    assert "# T007t: 同一目标区块跨 Quote 计划状态对比与 Guard 边界审查报告" in md
    assert "9c6884f0f1c923ffa84c197da8913b9856125939" in md
    assert "82970171" in md
    assert "6470111500234087404647586171487" in md
    assert "0.069721301966841115" in md
    assert "DEGENERATE" in md
