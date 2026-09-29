#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_shadow_grid_saturation.py -- comprehensive tests for R20 grid saturation
tagging and exclusion across daily_report.py and gate_check.py.

Tests:
  - classify_order_size_grid: USDG, USDC, WETH 10,000 USDG saturation detection.
  - Relative tolerance boundaries (1e-6 of 10,000 USDG, i.e. 0.01 USDG).
  - Quote modes not using the grid (e.g. "local", "local+verify") are recognized and NOT tagged.
  - Conversion impossible cases tagged SIZE_UNKNOWN (missing fields, zero/negative size, missing ETH price).
  - Daily report aggregation: pre-existing keys and values identical on fixture without saturated orders.
  - Daily report aggregation with saturated orders: proper counts, sums, and ex-sat ratios.
  - Gate 2 check: pre-existing keys identical on fixture without saturated orders.
  - Gate 2 check with saturated orders: saturation exclusion flips verdict from PASS to FAIL.
  - Gate 2 check preserves all-orders and hook-only-excluded numbers alongside ex-hook-and-sat.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.daily_report import (
    GRID_MAX_USDG, GRID_SATURATED_REL_TOL, build_report, classify_order_size_grid, render_markdown as render_daily_md,
)
from tools.shadow.gate_check import (
    GATE2_SUBMIT_LATENCY_MS, build_gate_report, compute_gate2_inputs, render_markdown as render_gate_md,
)
from tools.radar_full_scanner import AMOUNT_GRID_USDG


# ============================================================================
# 1. classify_order_size_grid Unit & Boundary Tests
# ============================================================================

def test_classify_order_size_grid_max_constant():
    # Grid max must be imported from tools.radar_full_scanner, equals 10,000 USDG
    assert GRID_MAX_USDG == float(max(AMOUNT_GRID_USDG))
    assert GRID_MAX_USDG == 10000.0
    assert GRID_SATURATED_REL_TOL == 1e-6


def test_classify_order_size_grid_usdg_and_usdc_saturated():
    # 10,000 USDG at 6 decimals = 10,000 * 10^6 = 10_000_000_000 wei
    order_usdg = {
        "quote_mode": "rpc",
        "size_asset": "USDG",
        "size_in_wei": 10_000 * 10**6,
    }
    assert classify_order_size_grid(order_usdg) == "SIZE_GRID_SATURATED"

    order_usdc = {
        "quote_mode": "rpc",
        "size_asset": "USDC",
        "size_in_wei": 10_000 * 10**6,
    }
    assert classify_order_size_grid(order_usdc) == "SIZE_GRID_SATURATED"


def test_classify_order_size_grid_weth_saturated():
    # WETH with eth_price_usd_used
    eth_price = 2500.0
    # 10,000 USDG / 2500 = 4 WETH = 4 * 10^18 wei
    weth_wei = int((10_000.0 / eth_price) * 10**18)
    order_weth = {
        "quote_mode": "rpc",
        "size_asset": "WETH",
        "size_in_wei": weth_wei,
        "eth_price_usd_used": eth_price,
    }
    assert classify_order_size_grid(order_weth) == "SIZE_GRID_SATURATED"

    # Also works if field is named eth_price
    order_weth_fallback = {
        "quote_mode": "rpc",
        "size_asset": "WETH",
        "size_in_wei": weth_wei,
        "eth_price": eth_price,
    }
    assert classify_order_size_grid(order_weth_fallback) == "SIZE_GRID_SATURATED"


def test_classify_order_size_grid_relative_tolerance_boundaries():
    # Relative tolerance is 1e-6 of 10,000 USDG = 0.01 USDG
    # Within tolerance: 10,000 + 0.009 USDG -> saturated
    size_within = int((10000.0 + 0.009) * 10**6)
    order_within = {"quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": size_within}
    assert classify_order_size_grid(order_within) == "SIZE_GRID_SATURATED"

    # Within tolerance on the low side: 10,000 - 0.009 USDG -> saturated
    size_within_low = int((10000.0 - 0.009) * 10**6)
    order_within_low = {"quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": size_within_low}
    assert classify_order_size_grid(order_within_low) == "SIZE_GRID_SATURATED"

    # Outside tolerance: 10,000 + 0.02 USDG -> clean
    size_outside = int((10000.0 + 0.02) * 10**6)
    order_outside = {"quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": size_outside}
    assert classify_order_size_grid(order_outside) == "CLEAN"

    # Outside tolerance on the low side: 10,000 - 0.02 USDG -> clean
    size_outside_low = int((10000.0 - 0.02) * 10**6)
    order_outside_low = {"quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": size_outside_low}
    assert classify_order_size_grid(order_outside_low) == "CLEAN"


def test_classify_order_size_grid_non_max_grid_tiers():
    # Other tiers: 25, 100, 300, 1000, 3000 USDG must be CLEAN
    for tier in (25, 100, 300, 1000, 3000):
        order = {"quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": tier * 10**6}
        assert classify_order_size_grid(order) == "CLEAN"


def test_classify_order_size_grid_non_grid_quote_modes_never_tagged():
    # Quote paths not using the grid (e.g. quote_mode != "rpc", such as local golden-section search)
    # must be recognized from the order's quote-path field and NOT tagged ("CLEAN") even if size equals 10,000 USDG.
    for mode in ("local", "local+verify", "golden_section"):
        order = {
            "quote_mode": mode,
            "size_asset": "USDG",
            "size_in_wei": 10_000 * 10**6,
        }
        assert classify_order_size_grid(order) == "CLEAN"


def test_classify_order_size_grid_size_unknown_cases():
    # Missing size_in_wei
    assert classify_order_size_grid({"quote_mode": "rpc", "size_asset": "USDG"}) == "SIZE_UNKNOWN"
    # Missing size_asset
    assert classify_order_size_grid({"quote_mode": "rpc", "size_in_wei": 10000 * 10**6}) == "SIZE_UNKNOWN"
    # Empty size_asset
    assert classify_order_size_grid({"quote_mode": "rpc", "size_asset": "", "size_in_wei": 10000 * 10**6}) == "SIZE_UNKNOWN"
    # Non-positive size_in_wei
    assert classify_order_size_grid({"quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": 0}) == "SIZE_UNKNOWN"
    assert classify_order_size_grid({"quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": -100}) == "SIZE_UNKNOWN"
    # Invalid size_in_wei string
    assert classify_order_size_grid({"quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": "invalid"}) == "SIZE_UNKNOWN"
    # WETH missing eth_price
    assert classify_order_size_grid({"quote_mode": "rpc", "size_asset": "WETH", "size_in_wei": 10**18}) == "SIZE_UNKNOWN"
    # WETH with non-positive eth_price
    assert classify_order_size_grid({"quote_mode": "rpc", "size_asset": "WETH", "size_in_wei": 10**18, "eth_price_usd_used": 0.0}) == "SIZE_UNKNOWN"
    assert classify_order_size_grid({"quote_mode": "rpc", "size_asset": "WETH", "size_in_wei": 10**18, "eth_price_usd_used": -100.0}) == "SIZE_UNKNOWN"
    # Unhandled asset
    assert classify_order_size_grid({"quote_mode": "rpc", "size_asset": "DAI", "size_in_wei": 10000 * 10**18}) == "SIZE_UNKNOWN"


# ============================================================================
# 2. Daily Report Integration Tests: Pre-existing Keys Unchanged & Saturated
# ============================================================================

def _write_session_files(session_dir: Path, orders: List[Dict[str, Any]], closings: List[Dict[str, Any]]):
    session_dir.mkdir(parents=True, exist_ok=True)
    with open(session_dir / "shadow_orders.jsonl", "w", encoding="utf-8") as f:
        for o in orders:
            rec = dict(o)
            rec.setdefault("schema_version", "r16-shadow0/1.0")
            f.write(json.dumps(rec) + "\n")
    with open(session_dir / "shadow_orders.live_reconcile.jsonl", "w", encoding="utf-8") as f:
        for c in closings:
            f.write(json.dumps(c) + "\n")


def test_daily_report_pre_existing_keys_unchanged_without_saturated_orders(tmp_path: Path):
    """Proves pre-existing keys and values in daily_report are 100% identical
    on a fixture without saturated orders."""
    session_dir = tmp_path / "clean_session"
    orders = [
        {
            "target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2",
            "venue_cheap": "v2", "venue_expensive": "v2",
            "detected_at_utc": 10.0, "quote_completed_at_utc": 10.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": False,
            "quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": 300 * 10**6,  # 300 USDG (non-saturated)
            "est_net_profit_usd": 15.0,
        },
        {
            "target_block": 101, "pool_cheap": "0xpool3", "pool_expensive": "0xpool4",
            "venue_cheap": "v2", "venue_expensive": "v2",
            "detected_at_utc": 11.0, "quote_completed_at_utc": 11.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": False,
            "quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": 1000 * 10**6,  # 1000 USDG (non-saturated)
            "est_net_profit_usd": 25.0,
        },
    ]
    closings = [
        {"target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2", "detected_at_utc": 10.0, "verdict": "WIN", "closing_block_number": 101},
        {"target_block": 101, "pool_cheap": "0xpool3", "pool_expensive": "0xpool4", "detected_at_utc": 11.0, "verdict": "WIN", "closing_block_number": 102},
    ]
    _write_session_files(session_dir, orders, closings)

    rep = build_report(session_dir)
    o = rep["orders"]

    # Pre-existing keys MUST have exact expected values
    assert o["total_orders"] == 2
    assert o["valid_samples"] == 2
    assert o["valid_ratio"] == 1.0
    assert o["total_orders_level0"] == 2
    assert o["valid_samples_level0"] == 2
    assert o["valid_ratio_level0"] == 1.0
    assert o["total_orders_degraded"] == 0
    assert o["valid_samples_degraded"] == 0
    assert o["valid_ratio_degraded"] == 0.0
    assert o["total_orders_warmup"] == 0
    assert o["tax_status_unknown"] == 0
    assert o["fee_status_unverified"] == 0
    assert o["unmatched_orders_no_closing_record"] == 0
    assert o["still_open_data_gap"] == 0

    # New additive keys reflect 0 saturated orders
    assert o["size_grid_saturated_orders"] == 0
    assert o["size_grid_saturated_valid_samples"] == 0
    assert o["size_grid_saturated_profit_usd_sum"] == 0.0
    assert o["size_unknown_orders"] == 0
    assert o["total_orders_level0_ex_grid_saturated"] == 2
    assert o["valid_samples_level0_ex_grid_saturated"] == 2
    assert o["valid_ratio_level0_ex_grid_saturated"] == 1.0


def test_daily_report_grid_saturated_orders_counts_and_sums(tmp_path: Path):
    """Tests daily_report when grid saturated orders are present."""
    session_dir = tmp_path / "sat_session"
    orders = [
        # Order 1: Clean non-saturated (300 USDG)
        {
            "target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2",
            "venue_cheap": "v2", "venue_expensive": "v2",
            "detected_at_utc": 10.0, "quote_completed_at_utc": 10.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": False,
            "quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": 300 * 10**6,
            "est_net_profit_usd": 10.0,
        },
        # Order 2: Grid saturated (10,000 USDG)
        {
            "target_block": 101, "pool_cheap": "0xpool3", "pool_expensive": "0xpool4",
            "venue_cheap": "v2", "venue_expensive": "v2",
            "detected_at_utc": 11.0, "quote_completed_at_utc": 11.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": False,
            "quote_mode": "rpc", "size_asset": "USDG", "size_in_wei": 10_000 * 10**6,
            "est_net_profit_usd": 150.0,
        },
        # Order 3: Size unknown (missing size_asset)
        {
            "target_block": 102, "pool_cheap": "0xpool5", "pool_expensive": "0xpool6",
            "venue_cheap": "v2", "venue_expensive": "v2",
            "detected_at_utc": 12.0, "quote_completed_at_utc": 12.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": False,
            "quote_mode": "rpc", "size_asset": "", "size_in_wei": 100 * 10**6,
            "est_net_profit_usd": 5.0,
        },
    ]
    closings = [
        {"target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2", "detected_at_utc": 10.0, "verdict": "WIN", "closing_block_number": 101},
        {"target_block": 101, "pool_cheap": "0xpool3", "pool_expensive": "0xpool4", "detected_at_utc": 11.0, "verdict": "WIN", "closing_block_number": 102},
        {"target_block": 102, "pool_cheap": "0xpool5", "pool_expensive": "0xpool6", "detected_at_utc": 12.0, "verdict": "WIN", "closing_block_number": 103},
    ]
    _write_session_files(session_dir, orders, closings)

    rep = build_report(session_dir)
    o = rep["orders"]

    assert o["total_orders_level0"] == 3
    assert o["valid_samples_level0"] == 3
    assert o["size_grid_saturated_orders"] == 1
    assert o["size_grid_saturated_valid_samples"] == 1
    assert o["size_grid_saturated_profit_usd_sum"] == 150.0
    assert o["size_unknown_orders"] == 1
    assert o["size_unknown_valid_samples"] == 1

    # Ex-grid-saturated population: 3 - 1 = 2 orders
    assert o["total_orders_level0_ex_grid_saturated"] == 2
    assert o["valid_samples_level0_ex_grid_saturated"] == 2
    assert o["valid_ratio_level0_ex_grid_saturated"] == 1.0

    md = render_daily_md(rep)
    assert "SIZE_GRID_SATURATED orders (chosen size = grid max 10,000 USDG): 1" in md
    assert "SIZE_UNKNOWN orders (conversion impossible): 1" in md


# ============================================================================
# 3. Gate 2 Check Tests: Pre-existing Keys Unchanged & Verdict Flip
# ============================================================================

def _make_session_fixture(
    session_dir: Path,
    n_orders: int,
    saturated_indices: List[int],
    hook_indices: List[int],
    clean_profit: float = 0.2,
    sat_profit: float = 100.0,
    gas_cost: float = 1.0,
):
    session_dir.mkdir(parents=True, exist_ok=True)
    orders = []
    closings = []
    block_arrivals = []

    for i in range(n_orders):
        p_c = f"0xc{i:03d}"
        v_c = "v2"
        if i in hook_indices:
            p_c = "0xhook_pool"
            v_c = "uniswap_v4"

        is_sat = i in saturated_indices
        size_wei = (10_000 * 10**6) if is_sat else (100 * 10**6)
        profit = sat_profit if is_sat else clean_profit

        o = {
            "target_block": 2000 + i, "pool_cheap": p_c, "pool_expensive": f"0xe{i:03d}",
            "venue_cheap": v_c, "venue_expensive": "v2",
            "detected_at_utc": float(i) + 1.0, "quote_completed_at_utc": float(i) + 1.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": False,
            "gas_source": "official_receipt",
            "gas_cost_usd": gas_cost,
            "est_net_profit_usd": profit,
            "quote_mode": "rpc",
            "size_asset": "USDG",
            "size_in_wei": size_wei,
        }
        c = {
            "target_block": 2000 + i, "pool_cheap": p_c, "pool_expensive": f"0xe{i:03d}",
            "detected_at_utc": float(i) + 1.0, "verdict": "WIN", "closing_block_number": 2000 + i + 1,
        }
        orders.append(o)
        closings.append(c)
        block_arrivals.append({"block_number": 2000 + i, "source": "block_clock", "arrival_utc": float(i) + 1.5})

    _write_session_files(session_dir, orders, closings)
    with open(session_dir / "block_arrivals.jsonl", "w", encoding="utf-8") as f:
        for b in block_arrivals:
            f.write(json.dumps(b) + "\n")
    (session_dir / "run_summary.json").write_text(json.dumps({"stats": {}}), encoding="utf-8")


def test_gate_check_pre_existing_keys_unchanged_without_saturated_orders(tmp_path: Path):
    """Proves pre-existing keys and values in gate_check are 100% identical
    on a fixture without saturated orders."""
    for label in ("s1", "s2"):
        _make_session_fixture(
            tmp_path / label,
            n_orders=32,
            saturated_indices=[],  # No saturated orders
            hook_indices=[],
            clean_profit=5.0,  # 5.0 USD profit vs 1.0 gas -> 5x > 3x -> PASS
            gas_cost=1.0,
        )

    rep = build_gate_report([tmp_path / "s1", tmp_path / "s2"])
    g2 = rep["gates"]["2"]

    # Pre-existing keys MUST match expected values
    assert g2["gate"] == 2
    assert g2["verdict"] == "PASS"
    assert g2["submit_latency_ms"] == GATE2_SUBMIT_LATENCY_MS
    assert g2["required_profit_to_gas_multiple"] == 3.0
    assert g2["total_win_event_count"] == 64
    assert abs(g2["total_win_profit_total_usd"] - 320.0) < 1e-6
    assert abs(g2["total_gas_cost_total_usd"] - 64.0) < 1e-6
    assert abs(g2["profit_to_gas_multiple"] - 5.0) < 1e-6
    assert rep["decision"] == "GO"


def test_gate2_excludes_grid_saturated_orders_flips_verdict(tmp_path: Path):
    """Tests that Gate 2 evaluates on population EXCLUDING grid saturated orders,
    flipping verdict from PASS to FAIL when remaining clean orders don't meet >3x multiple."""
    reg_path = tmp_path / "pool_registry.json"
    reg_path.write_text(json.dumps({
        "pools": {
            "0xhook_pool": {"venue": "uniswap_v4", "hooks": "0x" + "1" * 39 + "0"},
        }
    }), encoding="utf-8")

    # 32 orders per session:
    # - indices 0..1: clean non-saturated orders (profit 0.2 USD vs 1.0 USD gas -> 0.2x < 3x)
    # - indices 2..20: grid saturated orders (profit 100 USD vs 1.0 USD gas -> 100x)
    # - indices 21..31: hook orders (profit 100 USD vs 1.0 USD gas -> 100x)
    for label in ("s1", "s2"):
        _make_session_fixture(
            tmp_path / label,
            n_orders=32,
            saturated_indices=list(range(2, 21)),
            hook_indices=list(range(21, 32)),
            clean_profit=0.2,
            sat_profit=100.0,
            gas_cost=1.0,
        )

    rep = build_gate_report([tmp_path / "s1", tmp_path / "s2"], pool_registry=reg_path)
    g2 = rep["gates"]["2"]

    # When both hook risk AND grid saturated orders are excluded:
    # Only 2 clean orders per session remain (4 total WIN events)
    # Profit = 4 * 0.2 = 0.8 USD vs Gas = 4 * 1.0 = 4.0 USD -> multiple 0.2x <= 3.0x -> FAIL!
    assert g2["verdict"] == "FAIL"
    assert g2["total_win_event_count"] == 4
    assert abs(g2["total_win_profit_total_usd"] - 0.8) < 1e-6
    assert abs(g2["total_gas_cost_total_usd"] - 4.0) < 1e-6
    assert abs(g2["profit_to_gas_multiple"] - 0.2) < 1e-6
    assert rep["decision"] == "NO-GO"

    # All-orders figures are preserved:
    # 32 orders per session x 2 sessions = 64 WIN events
    assert "all_orders" in g2
    assert g2["all_orders"]["total_win_event_count"] == 64
    assert g2["all_orders"]["profit_to_gas_multiple"] > 3.0

    # Hook-only-excluded figures are preserved (excluding only hook orders, retaining saturated):
    # 2 clean + 19 saturated = 21 orders per session x 2 sessions = 42 WIN events
    assert "hook_only_excluded" in g2
    assert g2["hook_only_excluded"]["total_win_event_count"] == 42
    # 38 saturated orders x 100 USD + 4 clean orders x 0.2 USD = 3800.8 USD profit
    assert abs(g2["hook_only_excluded"]["total_win_profit_total_usd"] - 3800.8) < 1e-6
    assert abs(g2["hook_only_excluded"]["total_gas_cost_total_usd"] - 42.0) < 1e-6
    assert g2["hook_only_excluded"]["profit_to_gas_multiple"] > 3.0

    # Note contains all three populations
    assert "[EX-HOOK-AND-SAT]" in g2["note"]
    assert "[EX-HOOK-RISK]" in g2["note"]
    assert "[VALID ONLY]" in g2["note"]

    # Markdown rendering displays Gate 2 verdict and note
    md = render_gate_md(rep)
    assert "[EX-HOOK-AND-SAT]" in md
    assert "[EX-HOOK-RISK]" in md
    assert "[VALID ONLY]" in md
