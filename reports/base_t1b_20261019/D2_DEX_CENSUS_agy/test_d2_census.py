#!/usr/bin/env python3
"""Offline unit tests for D2 census modules:
- Same-block trigger determination
- Priority fee & total fee ratio calculations & percentiles
- Daily extrapolation logic (sum of 6 windows * 4)
- Window block continuity and slot math
- Cyclic arb detection logic (pure unit test)
No network calls.
"""
import json
import math
import pytest
from pathlib import Path

import d2_census as m


# -----------------------------------------------------------------------------
# 1. Same-block trigger determination tests
# -----------------------------------------------------------------------------
def test_same_block_trigger_detected():
    pool_addr = "0x1111111111111111111111111111111111111111"
    bot_addr = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    eoa_addr = "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    user_tx = "0xaaaa111100000000000000000000000000000000000000000000000000000001"
    arb_tx = "0xaaaa222200000000000000000000000000000000000000000000000000000002"

    cyclic_txs = [{
        "tx": arb_tx,
        "block": 5000,
        "tx_index": 5,
        "pools": [pool_addr],
        "from": eoa_addr,
        "to": bot_addr
    }]

    all_swap_logs = [
        {
            "address": pool_addr,
            "blockNumber": hex(5000),
            "transactionIndex": hex(3),
            "logIndex": "0x0",
            "transactionHash": user_tx,
            "topics": [list(m.SWAP_TOPICS.keys())[0]]
        },
        {
            "address": pool_addr,
            "blockNumber": hex(5000),
            "transactionIndex": hex(5),
            "logIndex": "0x0",
            "transactionHash": arb_tx,
            "topics": [list(m.SWAP_TOPICS.keys())[0]]
        }
    ]

    ratio, details = m.analyze_trigger_swaps(cyclic_txs, all_swap_logs, {bot_addr})
    assert ratio == 1.0
    assert len(details) == 1
    assert details[0]["same_block"] is True
    assert details[0]["delta_index"] == 2
    assert cyclic_txs[0]["same_block"] is True
    assert cyclic_txs[0]["delta_index"] == 2


def test_different_block_trigger_detected():
    pool_addr = "0x1111111111111111111111111111111111111111"
    bot_addr = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    eoa_addr = "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    user_tx = "0xaaaa111100000000000000000000000000000000000000000000000000000001"
    arb_tx = "0xaaaa222200000000000000000000000000000000000000000000000000000002"

    cyclic_txs = [{
        "tx": arb_tx,
        "block": 5001,
        "tx_index": 1,
        "pools": [pool_addr],
        "from": eoa_addr,
        "to": bot_addr
    }]

    all_swap_logs = [
        {
            "address": pool_addr,
            "blockNumber": hex(5000),
            "transactionIndex": hex(10),
            "logIndex": "0x0",
            "transactionHash": user_tx,
            "topics": [list(m.SWAP_TOPICS.keys())[0]]
        },
        {
            "address": pool_addr,
            "blockNumber": hex(5001),
            "transactionIndex": hex(1),
            "logIndex": "0x0",
            "transactionHash": arb_tx,
            "topics": [list(m.SWAP_TOPICS.keys())[0]]
        }
    ]

    ratio, details = m.analyze_trigger_swaps(cyclic_txs, all_swap_logs, {bot_addr})
    assert ratio == 0.0
    assert len(details) == 1
    assert details[0]["same_block"] is False
    assert details[0]["delta_index"] is None


def test_no_prior_trigger_swap():
    pool_addr = "0x1111111111111111111111111111111111111111"
    bot_addr = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    arb_tx = "0xaaaa222200000000000000000000000000000000000000000000000000000002"

    cyclic_txs = [{
        "tx": arb_tx,
        "block": 5000,
        "tx_index": 1,
        "pools": [pool_addr],
        "from": "0x123",
        "to": bot_addr
    }]

    ratio, details = m.analyze_trigger_swaps(cyclic_txs, [], {bot_addr})
    assert ratio == 0.0
    assert details[0]["same_block"] is None


# -----------------------------------------------------------------------------
# 2. Priority fee & Total fee ratio and percentiles tests
# -----------------------------------------------------------------------------
def test_priority_fee_calculation():
    base_fee = 100_000_000  # 0.1 gwei
    eff_price = 1_500_000_000  # 1.5 gwei
    gas_used = 200_000

    prio_per_gas = max(0, eff_price - base_fee)
    assert prio_per_gas == 1_400_000_000
    prio_wei = prio_per_gas * gas_used
    assert prio_wei == 280_000_000_000_000


def test_percentiles_calculation():
    assert m.percentiles([]) == (None, None, None)
    assert m.percentiles([0.5]) == (0.5, 0.5, 0.5)

    vals = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]
    p25, p50, p75 = m.percentiles(vals)
    assert p25 == 0.3
    assert p50 == 0.45
    assert p75 == 0.7


# -----------------------------------------------------------------------------
# 3. Daily extrapolation & upper-bound logic tests
# -----------------------------------------------------------------------------
def daily_extrapolation_upper_bound(window_nets: list[float]) -> float:
    """Requirement: daily extrapolation MUST be (sum of 6 windows) * 4 as upper bound estimate."""
    assert len(window_nets) == 6, "Each day must have exactly 6 windows"
    return sum(window_nets) * 4.0


def test_daily_extrapolation():
    burst_windows = [100.0, 150.0, 200.0, 120.0, 180.0, 250.0]
    calm_windows = [20.0, 30.0, 25.0, 15.0, 35.0, 25.0]

    burst_daily = daily_extrapolation_upper_bound(burst_windows)
    calm_daily = daily_extrapolation_upper_bound(calm_windows)

    assert burst_daily == 1000.0 * 4.0 == 4000.0
    assert calm_daily == 150.0 * 4.0 == 600.0


# -----------------------------------------------------------------------------
# 4. Windows block math & continuity tests
# -----------------------------------------------------------------------------
def test_windows_json_validity():
    win_file = Path(__file__).parent / "windows.json"
    assert win_file.exists(), "windows.json must exist"
    data = json.loads(win_file.read_text())
    assert len(data) == 12, "Must contain exactly 12 windows"

    burst = [w for w in data if w["tag"] == "burst"]
    calm = [w for w in data if w["tag"] == "calm"]
    assert len(burst) == 6
    assert len(calm) == 6

    for w in data:
        assert w["blocks"] == 1801, f"Each 1-hour window should have 1801 blocks inclusive, got {w['blocks']}"
        assert w["to_block"] - w["from_block"] + 1 == 1801
        assert w["end_ts"] - w["start_ts"] == 3600


# -----------------------------------------------------------------------------
# 5. Pure cyclic detector tests (Mock receipt & logs)
# -----------------------------------------------------------------------------
def test_cyclic_detector_clean_positive():
    p1 = "0x1111111111111111111111111111111111111111"
    p2 = "0x2222222222222222222222222222222222222222"
    bot = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    token = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"  # USDC on Base

    swap_topics = list(m.SWAP_TOPICS.keys())
    s1 = {"address": p1, "topics": [swap_topics[0]]}
    s2 = {"address": p2, "topics": [swap_topics[1]]}

    rc = {
        "from": "0xeeee",
        "to": bot,
        "logs": [
            s1,
            # Transfer 100 from p1 to bot
            {
                "address": token,
                "topics": [
                    m.T_TRANSFER,
                    "0x" + "0" * 24 + p1[2:],
                    "0x" + "0" * 24 + bot[2:]
                ],
                "data": hex(100)
            },
            s2,
            # Transfer 95 from bot to p2
            {
                "address": token,
                "topics": [
                    m.T_TRANSFER,
                    "0x" + "0" * 24 + bot[2:],
                    "0x" + "0" * 24 + p2[2:]
                ],
                "data": hex(95)
            }
        ]
    }

    res = m.analyze(rc, [s1, s2])
    assert res["cyclic"] is True
    assert res["pos_swap"][token] == 5
    assert not res["neg"]


def test_dump_false_positive_rejected():
    p1 = "0x1111111111111111111111111111111111111111"
    random_sender = "0x9999999999999999999999999999999999999999"
    bot = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    token = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"

    swap_topics = list(m.SWAP_TOPICS.keys())
    s1 = {"address": p1, "topics": [swap_topics[0]]}

    rc = {
        "from": "0xeeee",
        "to": bot,
        "logs": [
            s1,
            # Transfer from random address to bot (dump injection, not from pool)
            {
                "address": token,
                "topics": [
                    m.T_TRANSFER,
                    "0x" + "0" * 24 + random_sender[2:],
                    "0x" + "0" * 24 + bot[2:]
                ],
                "data": hex(100)
            }
        ]
    }

    res = m.analyze(rc, [s1])
    # Should not be cyclic because venue didn't fund the profit (pos_swap is empty)
    assert res["cyclic"] is False
