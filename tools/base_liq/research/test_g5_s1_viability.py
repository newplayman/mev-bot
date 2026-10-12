#!/usr/bin/env python3
"""Tests for G5 S1 Viability Assessment."""
import pytest
from tools.base_liq.research.g5_s1_viability import (
    detect_crash_windows,
    filter_participable_events,
    compute_viability_economics,
    cross_check_coverage,
    GAS_SUCCESS,
    GAS_EARLY_REVERT,
    ANNUAL_INFRA_USD,
)


def _make_dummy_event(ts: int, tx_hash: str, market_id: str, repaid: int, seized: int, lltv: int = 860000000000000000):
    return {
        "txHash": tx_hash,
        "timestamp": ts,
        "blockNumber": 50000000 + ts,
        "txIndex": 1,
        "logIndex": 1,
        "type": "Liquidation",
        "data": {
            "repaidAssets": repaid,
            "seizedAssets": seized,
        },
        "market": {
            "marketId": market_id,
            "lltv": str(lltv),
            "collateralAsset": {
                "decimals": 18,
                "symbol": "WETH",
                "price": {"usd": 2500.0}
            },
            "loanAsset": {
                "decimals": 6,
                "symbol": "USDC",
                "price": {"usd": 1.0}
            }
        }
    }


def test_detect_crash_windows_threshold():
    # 3 events within 60s -> NOT a crash window
    events = [
        _make_dummy_event(100, "0x1", "0xm1", 1000, 1000),
        _make_dummy_event(120, "0x2", "0xm1", 1000, 1000),
        _make_dummy_event(140, "0x3", "0xm1", 1000, 1000),
    ]
    wins = detect_crash_windows(events)
    assert len(wins) == 0

    # 4 events within 60s -> IS a crash window (>3)
    events.append(_make_dummy_event(150, "0x4", "0xm1", 1000, 1000))
    wins = detect_crash_windows(events)
    assert len(wins) == 1
    assert wins[0]["event_count"] == 4
    assert wins[0]["duration_s"] == 50


def test_detect_crash_windows_merging():
    # Two windows separated by 300s (< 600s) should merge
    # Window 1: ts 100..150 (4 events)
    events = [
        _make_dummy_event(100, "0x1", "0xm1", 1000, 1000),
        _make_dummy_event(110, "0x2", "0xm1", 1000, 1000),
        _make_dummy_event(120, "0x3", "0xm1", 1000, 1000),
        _make_dummy_event(130, "0x4", "0xm1", 1000, 1000),
    ]
    # Window 2: ts 450..480 (4 events)
    events += [
        _make_dummy_event(450, "0x5", "0xm1", 1000, 1000),
        _make_dummy_event(460, "0x6", "0xm1", 1000, 1000),
        _make_dummy_event(470, "0x7", "0xm1", 1000, 1000),
        _make_dummy_event(480, "0x8", "0xm1", 1000, 1000),
    ]
    wins = detect_crash_windows(events)
    assert len(wins) == 1
    assert wins[0]["event_count"] == 8
    assert wins[0]["start_ts"] == 100
    assert wins[0]["end_ts"] == 480
    assert wins[0]["duration_s"] == 380

    # Another window after 1200s (>= 600s) -> should NOT merge
    events += [
        _make_dummy_event(1700, "0x9", "0xm1", 1000, 1000),
        _make_dummy_event(1710, "0x10", "0xm1", 1000, 1000),
        _make_dummy_event(1720, "0x11", "0xm1", 1000, 1000),
        _make_dummy_event(1730, "0x12", "0xm1", 1000, 1000),
    ]
    wins2 = detect_crash_windows(events)
    assert len(wins2) == 2


def test_filter_participable_market_and_scaling():
    approved_markets = {
        "0xapproved": {"market_id": "0xapproved", "review_status": "approved"}
    }
    # 1. Unapproved market -> rejected
    # 2. Approved market, repay $100 (<$200), gross $20 -> kept without scaling
    # 3. Approved market, repay $1000 (>$200), orig gross $100 -> scaled to 200/1000 = 0.2, scaled gross $20 -> kept
    # 4. Approved market, repay $100, gross $2 (<$10) -> rejected below min profit
    raw_events = [
        _make_dummy_event(100, "0x1", "0xunapproved", 100000000, 48000000000000000), # 100 USDC repaid
        _make_dummy_event(101, "0x2", "0xapproved", 100000000, 48000000000000000),   # 100 USDC repaid, seized 0.048 WETH = $120, gross $20
        _make_dummy_event(102, "0x3", "0xapproved", 1000000000, 440000000000000000), # 1000 USDC repaid, seized 0.44 WETH = $1100, gross $100 -> scaled to $20
        _make_dummy_event(103, "0x4", "0xapproved", 100000000, 40800000000000000),   # 100 USDC repaid, seized 0.0408 WETH = $102, gross $2 (<$10 minProfit)
    ]
    windows = detect_crash_windows(raw_events)
    assert len(windows) == 1

    participable, stats = filter_participable_events(windows, approved_markets)
    assert len(participable) == 2
    assert stats["rejected_unapproved_market"] == 1
    assert stats["rejected_below_min_profit"] == 1

    # Check scaling
    p1 = participable[0]
    assert p1["repay_scaled"] is False
    assert p1["repaid_usd_scaled"] == 100.0

    p2 = participable[1]
    assert p2["repay_scaled"] is True
    assert p2["repaid_usd_scaled"] == 200.0
    assert pytest.approx(p2["scale_factor"], 1e-4) == 0.2
    assert pytest.approx(p2["scaled_asset_gross_usd"], 1e-2) == 20.0


def test_viability_economics():
    # Construct dummy participable events with total gross = $10,000
    events = []
    for i in range(100):
        events.append({
            "scaled_lif_gross_usd": 100.0,
            "scaled_asset_gross_usd": 120.0,
        })
    econ = compute_viability_economics(events, pf_le_1_50_ratio=0.30)
    pool = econ["participable_pool"]
    assert pool["total_participable_events"] == 100
    assert pool["effective_participable_events"] == 30
    assert pytest.approx(pool["effective_lif_gross_usd"]) == 3000.0

    scenarios = econ["scenarios"]
    neutral = scenarios["neutral_15pct"]
    # 30 * 15% = 4 won events
    # gross = 3000 * 0.15 = 450
    # gas cost = 30 attempts * 0.0459 = ~1.38
    # infra = 295.65
    # net = 450 - 1.38 - 295.65 = ~152.97
    assert neutral["won_gross_lif_usd"] == 450.0
    assert pytest.approx(neutral["net_annual_profit_lif_usd"], 1.0) == 153.0
    assert econ["recommendation"] in ["推进", "低成本待命"]
