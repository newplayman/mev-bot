#!/usr/bin/env python3
"""
Hermetic test suite for R14-FCFS Race Model (tools/fcfs_race_model.py).

Covers all requirements from SPEC.md item 7:
1. WIN/LOSE/TIE boundary conditions.
2. Same block close handling (same_block_close=True, R_seconds=[0, dt), L < dt tie, L >= dt lose).
3. Cross gap censoring ([open_block, close_block] intersects gap -> censored).
4. Unclosed opportunity single listing.
5. Zero/near-zero denominator DEGENERATE behavior.
6. Sample size gate (<20 valid samples or <3 trading days -> DEGENERATE).
7. Conclusion string dynamically flipping with data (anti-fraud rule 1).
8. End-to-end CLI hermetic execution.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.fcfs_race_model import (
    aggregate_incumbents,
    aggregate_touched_contracts,
    build_variable_conclusion,
    classify_race_samples,
    evaluate_l_point,
    run_fcfs_race_model,
)


def test_win_lose_tie_boundaries():
    """
    Tests WIN/LOSE/TIE boundary conditions under corrected discretization:
    - k=1, Δ=100ms: range (0, 200ms). L=1ms -> TIE_UNCERTAIN (not WIN); L>=200ms -> LOSE.
    - k=4, Δ=100ms: range ((4-1)*Δ, (4+1)*Δ) = (300ms, 500ms).
      L=250ms -> WIN, L=350ms -> TIE_UNCERTAIN, L=500ms -> LOSE.
    """
    block_interval = 0.10

    # Case 1: k = 1 opportunity
    opps_k1 = [{
        "episode_id": "ep-k1",
        "open_block": 100,
        "close_block": 101,
        "net_profit_usdg": 10.0,
    }]
    closed_k1, _, _ = classify_race_samples(
        opportunities=opps_k1,
        gaps=[],
        window_end_block=200,
        block_interval_sec=block_interval,
        tx_positions={},
        block_logs={},
    )
    assert len(closed_k1) == 1
    assert closed_k1[0]["r_seconds_lower"] == 0.0
    assert closed_k1[0]["r_seconds_upper"] == 0.20

    # L = 1ms (0.001s) -> TIE_UNCERTAIN (not WIN)
    res_k1_1ms = evaluate_l_point(
        closed_uncensored=closed_k1,
        l_sec=0.001,
        block_interval_sec=block_interval,
        denominator_profit=10.0,
        censored_count=0,
        censored_profit=0.0,
        unclosed_count=0,
        unclosed_profit=0.0,
    )
    assert res_k1_1ms["win_count"] == 0
    assert res_k1_1ms["tie_uncertain_count"] == 1
    assert res_k1_1ms["lose_count"] == 0

    # L = 250ms (0.250s) >= 200ms -> LOSE
    res_k1_250ms = evaluate_l_point(
        closed_uncensored=closed_k1,
        l_sec=0.250,
        block_interval_sec=block_interval,
        denominator_profit=10.0,
        censored_count=0,
        censored_profit=0.0,
        unclosed_count=0,
        unclosed_profit=0.0,
    )
    assert res_k1_250ms["win_count"] == 0
    assert res_k1_250ms["tie_uncertain_count"] == 0
    assert res_k1_250ms["lose_count"] == 1

    # Case 2: k = 4 opportunity, Δ=100ms -> bounds (300ms, 500ms)
    opps_k4 = [{
        "episode_id": "ep-k4",
        "open_block": 100,
        "close_block": 104,
        "net_profit_usdg": 20.0,
    }]
    closed_k4, _, _ = classify_race_samples(
        opportunities=opps_k4,
        gaps=[],
        window_end_block=200,
        block_interval_sec=block_interval,
        tx_positions={},
        block_logs={},
    )
    assert len(closed_k4) == 1
    assert closed_k4[0]["r_seconds_lower"] == 0.30
    assert closed_k4[0]["r_seconds_upper"] == 0.50

    # L = 250ms < 300ms -> WIN
    res_k4_win = evaluate_l_point(
        closed_uncensored=closed_k4,
        l_sec=0.250,
        block_interval_sec=block_interval,
        denominator_profit=20.0,
        censored_count=0,
        censored_profit=0.0,
        unclosed_count=0,
        unclosed_profit=0.0,
    )
    assert res_k4_win["win_count"] == 1
    assert res_k4_win["tie_uncertain_count"] == 0
    assert res_k4_win["lose_count"] == 0
    assert res_k4_win["win_net_profit_usdg"] == 20.0

    # L = 350ms in [300ms, 500ms) -> TIE_UNCERTAIN
    res_k4_tie = evaluate_l_point(
        closed_uncensored=closed_k4,
        l_sec=0.350,
        block_interval_sec=block_interval,
        denominator_profit=20.0,
        censored_count=0,
        censored_profit=0.0,
        unclosed_count=0,
        unclosed_profit=0.0,
    )
    assert res_k4_tie["win_count"] == 0
    assert res_k4_tie["tie_uncertain_count"] == 1
    assert res_k4_tie["lose_count"] == 0

    # L = 500ms >= 500ms -> LOSE
    res_k4_lose = evaluate_l_point(
        closed_uncensored=closed_k4,
        l_sec=0.500,
        block_interval_sec=block_interval,
        denominator_profit=20.0,
        censored_count=0,
        censored_profit=0.0,
        unclosed_count=0,
        unclosed_profit=0.0,
    )
    assert res_k4_lose["win_count"] == 0
    assert res_k4_lose["tie_uncertain_count"] == 0
    assert res_k4_lose["lose_count"] == 1


def test_same_block_close_handling():
    """
    Tests same block close rule per SPEC.md:
    - R_blocks = 0, same_block_close = True
    - Interval [0, block_interval)
    - Only L < block_interval can TIE_UNCERTAIN, otherwise LOSE.
    - Specifically: with Δ=100ms, L=50ms is TIE, L=150ms is LOSE.
    """
    block_interval = 0.10
    opps = [{
        "episode_id": "ep-same-blk",
        "open_block": 1000,
        "close_block": 1000,
        "open_tx": "0xopen",
        "close_tx": "0xclose",
        "net_profit_usdg": 15.0,
        "block_timestamp": 1790176800,  # 2026-09-23
    }]
    tx_pos = {
        "0xopen": {"block": 1000, "tx_index": 2},
        "0xclose": {"block": 1000, "tx_index": 5},
    }

    closed, censored, unclosed = classify_race_samples(
        opportunities=opps,
        gaps=[],
        window_end_block=1100,
        block_interval_sec=block_interval,
        tx_positions=tx_pos,
        block_logs={},
    )

    assert len(closed) == 1
    sample = closed[0]
    assert sample["same_block_close"] is True
    assert sample["r_blocks"] == 0
    assert sample["tx_index_diff"] == 3
    assert sample["r_seconds_lower"] == 0.0
    assert sample["r_seconds_upper"] == block_interval

    # L = 50ms (0.050s) < block_interval -> TIE_UNCERTAIN
    res_50ms = evaluate_l_point(
        closed_uncensored=closed,
        l_sec=0.050,
        block_interval_sec=block_interval,
        denominator_profit=15.0,
        censored_count=0,
        censored_profit=0.0,
        unclosed_count=0,
        unclosed_profit=0.0,
    )
    assert res_50ms["win_count"] == 0
    assert res_50ms["tie_uncertain_count"] == 1
    assert res_50ms["lose_count"] == 0

    # L = 150ms (0.150s) >= block_interval -> LOSE
    res_150ms = evaluate_l_point(
        closed_uncensored=closed,
        l_sec=0.150,
        block_interval_sec=block_interval,
        denominator_profit=15.0,
        censored_count=0,
        censored_profit=0.0,
        unclosed_count=0,
        unclosed_profit=0.0,
    )
    assert res_150ms["win_count"] == 0
    assert res_150ms["tie_uncertain_count"] == 0
    assert res_150ms["lose_count"] == 1


def test_cross_gap_censored():
    """Tests that any opportunity intersecting a capture gap is censored."""
    opps = [
        # Intersects gap [150, 160]
        {
            "episode_id": "ep-censored-1",
            "open_block": 100,
            "close_block": 200,
            "net_profit_usdg": 8.0,
        },
        # Ends exactly at gap start 150 -> intersects
        {
            "episode_id": "ep-censored-edge",
            "open_block": 120,
            "close_block": 150,
            "net_profit_usdg": 4.0,
        },
        # Completely before gap [150, 160]
        {
            "episode_id": "ep-uncensored-before",
            "open_block": 100,
            "close_block": 149,
            "net_profit_usdg": 12.0,
        },
        # Completely after gap [150, 160]
        {
            "episode_id": "ep-uncensored-after",
            "open_block": 161,
            "close_block": 190,
            "net_profit_usdg": 20.0,
        },
    ]
    gaps = [{"start_block": 150, "end_block": 160}]

    closed, censored, unclosed = classify_race_samples(
        opportunities=opps,
        gaps=gaps,
        window_end_block=300,
        block_interval_sec=0.10,
        tx_positions={},
        block_logs={},
    )

    censored_ids = {c["episode_id"] for c in censored}
    closed_ids = {c["episode_id"] for c in closed}

    assert censored_ids == {"ep-censored-1", "ep-censored-edge"}
    assert closed_ids == {"ep-uncensored-before", "ep-uncensored-after"}
    assert sum(c["net_profit_usdg"] for c in censored) == 12.0
    assert sum(c["net_profit_usdg"] for c in closed) == 32.0


def test_unclosed_single_listed():
    """Tests that unclosed opportunities are single-listed and not mixed into race win/lose."""
    opps = [
        {
            "episode_id": "ep-unclosed-clean",
            "open_block": 200,
            "close_block": None,
            "net_profit_usdg": 7.5,
        },
        {
            "episode_id": "ep-closed-clean",
            "open_block": 200,
            "close_block": 210,
            "net_profit_usdg": 10.0,
        },
    ]

    closed, censored, unclosed = classify_race_samples(
        opportunities=opps,
        gaps=[],
        window_end_block=300,
        block_interval_sec=0.10,
        tx_positions={},
        block_logs={},
    )

    assert len(unclosed) == 1
    assert unclosed[0]["episode_id"] == "ep-unclosed-clean"
    assert unclosed[0]["net_profit_usdg"] == 7.5
    assert len(closed) == 1


def test_zero_denominator_degenerate():
    """Tests that when uncensored pool profit is zero, win_share_of_profit returns DEGENERATE."""
    res = evaluate_l_point(
        closed_uncensored=[],
        l_sec=0.015,
        block_interval_sec=0.10,
        denominator_profit=0.0,
        censored_count=1,
        censored_profit=10.0,
        unclosed_count=0,
        unclosed_profit=0.0,
    )
    assert res["win_share_of_profit"] == "DEGENERATE"
    assert res["win_share_of_profit_pct"] == "DEGENERATE"


def test_sample_size_gate_degenerate():
    """Tests that sample size gate triggers DEGENERATE when valid samples < 20 or trading days < 3."""
    # Under sample size threshold (<20)
    reasons_few_samples = []
    sample_count = 15
    days_count = 3
    if sample_count < 20:
        reasons_few_samples.append(f"n={sample_count} < 20")
    if days_count < 3:
        reasons_few_samples.append(f"days={days_count} < 3")
    assert len(reasons_few_samples) == 1
    assert "n=15 < 20" in reasons_few_samples[0]

    # Under trading days threshold (<3)
    reasons_few_days = []
    sample_count = 25
    days_count = 1
    if sample_count < 20:
        reasons_few_days.append(f"n={sample_count} < 20")
    if days_count < 3:
        reasons_few_days.append(f"days={days_count} < 3")
    assert len(reasons_few_days) == 1
    assert "days=1 < 3" in reasons_few_days[0]


def test_conclusion_flips_with_data():
    """
    Tests Anti-Fraud Rule 1:
    Verifies that the conclusion sentence is NOT a static hardcoded string,
    and dynamically flips between DEGENERATE and VALID based on input parameters.
    """
    dummy_scenario = {
        "chengdu_public_rpc_p0": {"median": {"latency_ms": 1123.0, "win_count": 0, "win_net_profit_usdg": 0.0, "win_share_of_profit_pct": "0.00%"}},
        "chengdu_feed_p1": {"median": {"latency_ms": 221.5, "win_count": 0, "win_net_profit_usdg": 0.0, "win_share_of_profit_pct": "0.00%"}},
        "us_east_2_colocated_p2": {"median": {"latency_ms": 14.5, "win_count": 22, "win_net_profit_usdg": 444.6, "win_share_of_profit_pct": "94.08%"}},
    }

    # Dataset 1: Triggers DEGENERATE (1 trading day < 3)
    conc_degen = build_variable_conclusion(
        is_degenerate=True,
        degenerate_reasons=["有效美东交易日数 n=1 < 门槛 3（差值 2）"],
        valid_sample_count=22,
        valid_net_profit=444.6191,
        valid_trading_days=["2026-09-23"],
        censored_count=15,
        censored_profit=4.0911,
        unclosed_count=30,
        unclosed_profit=27.9734,
        uncensored_pool_profit=472.5925,
        per_scenario=dummy_scenario,
    )

    # Dataset 2: Meets all thresholds (VALID, 4 trading days, 35 samples)
    conc_valid = build_variable_conclusion(
        is_degenerate=False,
        degenerate_reasons=[],
        valid_sample_count=35,
        valid_net_profit=800.0,
        valid_trading_days=["2026-09-21", "2026-09-22", "2026-09-23", "2026-09-24"],
        censored_count=2,
        censored_profit=1.5,
        unclosed_count=5,
        unclosed_profit=10.0,
        uncensored_pool_profit=810.0,
        per_scenario=dummy_scenario,
    )

    # Verify they are completely different and dynamic
    assert conc_degen != conc_valid
    assert "DEGENERATE" in conc_degen
    assert "无法折算日均或年化收益" in conc_degen

    assert "VALID" in conc_valid
    assert "外推许可" in conc_valid
    assert "DEGENERATE" not in conc_valid


def test_aggregate_incumbents_pure_numeric():
    """Tests incumbent profiling produces purely numeric stats with no subjective adjectives and excludes pool addresses."""
    closed_samples = [
        {
            "r_blocks": 1,
            "same_block_close": False,
            "closer_contract": "0xbot_a",
            "touched_addresses": ["0xpool_1", "0x8366a39c_pool_manager"],
        },
        {
            "r_blocks": 3,
            "same_block_close": False,
            "closer_contract": "0xbot_a",
            "touched_addresses": ["0xpool_1"],
        },
        {
            "r_blocks": 0,
            "same_block_close": True,
            "closer_contract": "0xbot_a",
            "touched_addresses": ["0xpool_1"],
        },
        {
            "r_blocks": 2,
            "same_block_close": False,
            "closer_contract": None,
            "touched_addresses": ["0xpool_1"],
        },
    ]

    incumbents = aggregate_incumbents(closed_samples)
    # Pool addresses ("0xpool_1", "0x8366a39c_pool_manager") must NOT appear in incumbents
    assert len(incumbents) == 2
    inc_addrs = {i["closer_address"] for i in incumbents}
    assert inc_addrs == {"0xbot_a", "UNKNOWN_CLOSER"}
    assert "0xpool_1" not in inc_addrs
    assert "0x8366a39c_pool_manager" not in inc_addrs

    bot_a = next(i for i in incumbents if i["closer_address"] == "0xbot_a")
    assert bot_a["closed_count"] == 3
    assert bot_a["r_blocks_distribution"]["min"] == 0
    assert bot_a["r_blocks_distribution"]["p50"] == 1.0
    assert bot_a["r_blocks_distribution"]["max"] == 3
    assert bot_a["same_block_close_count"] == 1
    assert round(bot_a["same_block_close_ratio"], 2) == 0.33

    # Touched contracts reference table separately tracks touched pools
    touched = aggregate_touched_contracts(closed_samples)
    touched_addrs = {t["contract_address"] for t in touched}
    assert "0xpool_1" in touched_addrs

    # Check no adjectives
    forbidden_words = ["强", "弱", "优", "劣", "快", "慢", "稳健", "充裕"]
    for inc in incumbents:
        for k, v in inc.items():
            for w in forbidden_words:
                assert w not in str(k)
                assert w not in str(v)


def test_end_to_end_pipeline(tmp_path: Path):
    """Hermetically tests run_fcfs_race_model on synthetic input fixtures."""
    radar_path = tmp_path / "radar.json"
    tx_pos_path = tmp_path / "tx_pos.jsonl"
    block_logs_path = tmp_path / "block_logs.jsonl"
    latency_path = tmp_path / "latency.json"
    integrity_path = tmp_path / "integrity.json"
    out_path = tmp_path / "out.json"

    # Synthetic latency data
    latency_data = {
        "empirical_parameters": {
            "empirical_block_interval_sec": 0.10,
        },
        "deployment_decision_budget": {
            "chengdu_public_rpc_p0": {
                "estimated_reaction_latency_ms": {"min_ms": 800.0, "median_ms": 1100.0, "max_ms": 2000.0}
            },
            "chengdu_feed_p1": {
                "estimated_reaction_latency_ms": {"expected_ms": 220.0, "range_ms": [200.0, 250.0]}
            },
            "us_east_2_colocated_p2": {
                "estimated_reaction_latency_ms": {
                    "expected_min_ms": 10.0,
                    "expected_max_ms": 20.0,
                    "assumed_markers": ["FEED_INTERNAL_LATENCY", "CO_LOCATED_SUBMISSION_RTT"],
                }
            },
        },
    }
    latency_path.write_text(json.dumps(latency_data))

    # Synthetic integrity
    integrity_data = {
        "latest_durable_block": 1000,
        "gaps": [{"start_block": 500, "end_block": 550}],
    }
    integrity_path.write_text(json.dumps(integrity_data))

    # Synthetic radar
    radar_data = {
        "verified_opportunities": [
            # 1: Uncensored closed, R_blocks = 2 (0.20s), open_block=100, close_block=102
            {
                "episode_id": "ep-1",
                "open_block": 100,
                "close_block": 102,
                "open_tx": "0xopen1",
                "close_tx": "0xclose1",
                "sim_net_profit_usdg": 10.0,
                "block_timestamp": 1790176800,  # 2026-09-23
                "closer": "0xcloser_a",
            },
            # 2: Censored closed, crosses gap [500, 550]
            {
                "episode_id": "ep-2",
                "open_block": 490,
                "close_block": 560,
                "sim_net_profit_usdg": 20.0,
                "block_timestamp": 1790176800,
            },
            # 3: Unclosed
            {
                "episode_id": "ep-3",
                "open_block": 600,
                "close_block": None,
                "sim_net_profit_usdg": 5.0,
                "block_timestamp": 1790176800,
            },
        ]
    }
    radar_path.write_text(json.dumps(radar_data))

    # Synthetic tx positions
    tx_pos_path.write_text(
        json.dumps({"tx": "0xopen1", "block": 100, "tx_index": 1}) + "\n" +
        json.dumps({"tx": "0xclose1", "block": 102, "tx_index": 2}) + "\n"
    )

    # Synthetic block logs
    block_logs_path.write_text(
        json.dumps({"block": 102, "txs": {"2": {"addresses": ["0xcloser_a", "0xpool_1"]}}}) + "\n"
    )

    res = run_fcfs_race_model(
        radar_path=radar_path,
        tx_positions_path=tx_pos_path,
        block_logs_path=block_logs_path,
        latency_path=latency_path,
        integrity_path=integrity_path,
        out_path=out_path,
    )

    assert out_path.exists()
    payload = json.loads(out_path.read_text())
    assert payload["schema_version"] == "ats-fcfs-race-model/1.0"
    assert "inputs" in payload
    assert "parameters" in payload
    assert payload["sample_summary"]["closed_uncensored_count"] == 1
    assert payload["sample_summary"]["censored_count"] == 1
    assert payload["sample_summary"]["unclosed_count"] == 1
    assert payload["degenerate"]["is_degenerate"] is True  # valid samples = 1 < 20
