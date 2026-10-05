#!/usr/bin/env python3
"""
tools/test_shadow_daily_report.py -- unit tests for tools/shadow/daily_report.py's
pure helpers (is_valid_sample per dispatch §4, compute_ru_degradation_windows).
The full pipeline-to-report path is covered by tools/test_shadow_c5_e2e.py.
"""
from __future__ import annotations

import sys
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.daily_report import (
    build_report, compute_ru_degradation_windows, is_valid_sample, render_markdown,
)


def _order(lag=0, tax="KNOWN", fee="VERIFIED"):
    order = {"lag_blocks_at_quote": lag, "tax_status": tax}
    if fee is not _NO_FEE_FIELD:
        order["fee_status"] = fee
    return order


# Sentinel distinct from None -- `fee=None` on a real order means the field
# was explicitly written as JSON null; a historical pre-R18-C4 record has NO
# "fee_status" key AT ALL, which is the scenario this sentinel builds.
_NO_FEE_FIELD = object()


def _closing(verdict="WIN", reason_code=None):
    return {"verdict": verdict, "reason_code": reason_code}


def test_valid_sample_win_lose_tie_are_valid():
    for v in ("WIN", "LOSE", "TIE"):
        assert is_valid_sample(_order(), _closing(verdict=v)) is True


def test_valid_sample_still_open_no_close_within_horizon_is_valid():
    assert is_valid_sample(_order(), _closing(verdict="STILL_OPEN", reason_code="NO_CLOSE_WITHIN_HORIZON")) is True


def test_valid_sample_still_open_data_gap_is_not_valid():
    assert is_valid_sample(_order(), _closing(verdict="STILL_OPEN", reason_code="DATA_GAP")) is False


def test_valid_sample_still_open_pending_anchor_is_not_valid():
    assert is_valid_sample(_order(), _closing(verdict="STILL_OPEN", reason_code="PENDING_ANCHOR_AT_SHUTDOWN")) is False


def test_valid_sample_still_open_pair_not_watched_is_not_valid():
    assert is_valid_sample(_order(), _closing(verdict="STILL_OPEN", reason_code="PAIR_NOT_WATCHED")) is False


def test_valid_sample_lag_too_high_is_not_valid():
    assert is_valid_sample(_order(lag=3), _closing()) is False


def test_valid_sample_lag_none_is_not_valid():
    assert is_valid_sample(_order(lag=None), _closing()) is False


def test_valid_sample_lag_0_1_2_are_all_ok():
    for lag in (0, 1, 2):
        assert is_valid_sample(_order(lag=lag), _closing()) is True


def test_valid_sample_tax_unknown_is_not_valid():
    assert is_valid_sample(_order(tax="UNKNOWN"), _closing()) is False


def test_valid_sample_no_closing_record_at_all_is_not_valid():
    assert is_valid_sample(_order(), None) is False


def test_valid_sample_tax_known_fee_unverified_is_not_valid():
    # Coordinator review, 2026-09-28: dispatch §4 requires BOTH tax_status
    # AND fee_status known -- an UNVERIFIED fee (pool_registry.json
    # fallback, or a v2_fee_table.toml entry with verified=false) must not
    # be silently counted as a valid sample just because tax is KNOWN.
    assert is_valid_sample(_order(tax="KNOWN", fee="UNVERIFIED"), _closing()) is False


def test_valid_sample_missing_fee_status_field_is_not_valid():
    # A historical record written before R18-C4 added fee_status has NO
    # "fee_status" key at all -- order.get("fee_status") is None, which
    # must be treated as unknown (never defaulted to KNOWN/VERIFIED).
    order = _order(tax="KNOWN", fee=_NO_FEE_FIELD)
    assert "fee_status" not in order
    assert is_valid_sample(order, _closing()) is False


def test_valid_sample_tax_and_fee_both_known_is_valid():
    assert is_valid_sample(_order(tax="KNOWN", fee="VERIFIED"), _closing()) is True


def test_compute_ru_degradation_windows_splits_by_level():
    events = [
        {"event": "ru_degradation_change", "ts_utc": 1010.0, "level": 1, "tokens": 0.0, "direction": "degrade", "step": "X"},
        {"event": "ru_degradation_change", "ts_utc": 1020.0, "level": 0, "tokens": 100.0, "direction": "recover", "step": "X"},
    ]
    windows = compute_ru_degradation_windows(events, session_start=1000.0, session_end=1030.0)
    # level 0: [1000,1010) + [1020,1030) = 10 + 10 = 20s; level 1: [1010,1020) = 10s
    assert windows["seconds_by_level"]["0"] == 20.0
    assert windows["seconds_by_level"]["1"] == 10.0
    assert windows["session_seconds"] == 30.0
    assert windows["degradation_events"] == 2


def test_compute_ru_degradation_windows_no_events_is_all_level_zero():
    windows = compute_ru_degradation_windows([], session_start=1000.0, session_end=1060.0)
    assert windows["seconds_by_level"]["0"] == 60.0


def test_compute_ru_degradation_windows_insufficient_bounds_returns_empty():
    windows = compute_ru_degradation_windows([], session_start=None, session_end=None)
    assert windows["seconds_by_level"] == {}


def _write_minimal_session(session_dir: Path, orders: list, closings: list) -> None:
    session_dir.mkdir(parents=True, exist_ok=True)
    normalized_orders = [
        (dict(schema_version="r16-shadow0/1.0", **o) if isinstance(o, dict) and "schema_version" not in o else o)
        for o in orders
    ]
    (session_dir / "shadow_orders.jsonl").write_text(
        "\n".join(json.dumps(o) for o in normalized_orders) + ("\n" if normalized_orders else ""), encoding="utf-8"
    )
    (session_dir / "shadow_orders.live_reconcile.jsonl").write_text(
        "\n".join(json.dumps(c) for c in closings) + ("\n" if closings else ""), encoding="utf-8"
    )
    (session_dir / "run_summary.json").write_text(json.dumps({"stats": {}}), encoding="utf-8")


def test_daily_report_unchanged_without_flag(tmp_path: Path):
    session_dir = tmp_path / "sess"
    orders = [
        {
            "target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2",
            "venue_cheap": "v2", "venue_expensive": "v2",
            "detected_at_utc": 10.0, "quote_completed_at_utc": 10.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": False,
        }
    ]
    closings = [{"target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2", "detected_at_utc": 10.0, "verdict": "WIN", "closing_block_number": 101}]
    _write_minimal_session(session_dir, orders, closings)

    rep = build_report(session_dir)
    assert "pool_registry" not in rep
    assert "hook_risk_orders" not in rep["orders"]
    assert "valid_samples_level0_ex_hook_risk" not in rep["orders"]

    md = render_markdown(rep)
    assert "EXCLUDING hook risk" not in md
    assert "HOOK_RISK orders" not in md


def test_daily_report_with_pool_registry(tmp_path: Path):
    reg_path = tmp_path / "registry.json"
    reg_path.write_text(json.dumps({
        "pools": {
            "0xhook_v4": {"venue": "uniswap_v4", "hooks": "0x" + "2" * 40},
            "0xclean_v4": {"venue": "uniswap_v4", "hooks": "0x" + "0" * 40},
        }
    }), encoding="utf-8")

    session_dir = tmp_path / "sess"
    orders = [
        # Clean order: clean V4
        {
            "target_block": 100, "pool_cheap": "0xclean_v4", "pool_expensive": "0xpool2",
            "venue_cheap": "uniswap_v4", "venue_expensive": "v2",
            "detected_at_utc": 10.0, "quote_completed_at_utc": 10.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": False,
        },
        # Hook risk order: hooked V4
        {
            "target_block": 101, "pool_cheap": "0xhook_v4", "pool_expensive": "0xpool2",
            "venue_cheap": "uniswap_v4", "venue_expensive": "v2",
            "detected_at_utc": 11.0, "quote_completed_at_utc": 11.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": False,
        },
        # Unknown hook order: unlisted V4
        {
            "target_block": 102, "pool_cheap": "0xunknown_v4", "pool_expensive": "0xpool2",
            "venue_cheap": "uniswap_v4", "venue_expensive": "v2",
            "detected_at_utc": 12.0, "quote_completed_at_utc": 12.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": False,
        },
    ]
    closings = [
        {"target_block": 100, "pool_cheap": "0xclean_v4", "pool_expensive": "0xpool2", "detected_at_utc": 10.0, "verdict": "WIN", "closing_block_number": 101},
        {"target_block": 101, "pool_cheap": "0xhook_v4", "pool_expensive": "0xpool2", "detected_at_utc": 11.0, "verdict": "WIN", "closing_block_number": 102},
        {"target_block": 102, "pool_cheap": "0xunknown_v4", "pool_expensive": "0xpool2", "detected_at_utc": 12.0, "verdict": "WIN", "closing_block_number": 103},
    ]
    _write_minimal_session(session_dir, orders, closings)

    rep = build_report(session_dir, pool_registry=reg_path)
    assert rep["pool_registry"] == str(reg_path)
    o = rep["orders"]
    assert o["total_orders_level0"] == 3
    assert o["valid_samples_level0"] == 3
    assert o["hook_risk_orders"] == 1
    assert o["hook_unknown_orders"] == 1
    assert o["hook_risk_valid_samples_level0"] == 1
    assert o["hook_unknown_valid_samples_level0"] == 1
    assert o["total_orders_level0_ex_hook_risk"] == 1
    assert o["valid_samples_level0_ex_hook_risk"] == 1
    assert o["valid_ratio_level0_ex_hook_risk"] == 1.0

    md = render_markdown(rep)
    assert "EXCLUDING hook risk/unknown" in md
    assert "HOOK_RISK orders (touching V4 hooks!=0): 1" in md
    assert "HOOK_UNKNOWN orders (touching V4 unknown hooks): 1" in md


def test_daily_report_warmup_hook_risk_order_excluded_from_ex_hook_totals(tmp_path: Path):
    """Regression test (R20 PR #75 review finding): a warmup order that touches
    a HOOK_RISK/HOOK_UNKNOWN pool must NOT be subtracted from
    total_orders_ex_hook_risk/valid_samples_ex_hook_risk, since warmup orders
    are already excluded from total_orders/valid_count entirely (R19-RU). The
    original implementation counted the warmup order's hook tag anyway,
    under-counting total_orders_ex_hook_risk below the true level0+degraded
    ex-hook-risk population."""
    reg_path = tmp_path / "registry.json"
    reg_path.write_text(json.dumps({
        "pools": {
            "0xhook_v4": {"venue": "uniswap_v4", "hooks": "0x" + "2" * 40},
            "0xclean_v4": {"venue": "uniswap_v4", "hooks": "0x" + "0" * 40},
        }
    }), encoding="utf-8")

    session_dir = tmp_path / "sess"
    orders = [
        # A warmup order that happens to touch the hooked V4 pool -- excluded
        # from total_orders/valid_count entirely, and must stay excluded from
        # the ex-hook-risk aggregates too (they mirror the same population).
        {
            "target_block": 99, "pool_cheap": "0xhook_v4", "pool_expensive": "0xpool2",
            "venue_cheap": "uniswap_v4", "venue_expensive": "v2",
            "detected_at_utc": 9.0, "quote_completed_at_utc": 9.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": True,
        },
        # One clean, non-warmup, level0 order.
        {
            "target_block": 100, "pool_cheap": "0xclean_v4", "pool_expensive": "0xpool2",
            "venue_cheap": "uniswap_v4", "venue_expensive": "v2",
            "detected_at_utc": 10.0, "quote_completed_at_utc": 10.0,
            "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
            "ru_degrade_level_at_detection": 0, "warmup": False,
        },
    ]
    closings = [
        {"target_block": 99, "pool_cheap": "0xhook_v4", "pool_expensive": "0xpool2", "detected_at_utc": 9.0, "verdict": "WIN", "closing_block_number": 100},
        {"target_block": 100, "pool_cheap": "0xclean_v4", "pool_expensive": "0xpool2", "detected_at_utc": 10.0, "verdict": "WIN", "closing_block_number": 101},
    ]
    _write_minimal_session(session_dir, orders, closings)

    rep = build_report(session_dir, pool_registry=reg_path)
    o = rep["orders"]

    # Warmup order excluded from total_orders/valid_count entirely (R19-RU).
    assert o["total_orders_warmup"] == 1
    assert o["total_orders"] == 1
    assert o["valid_samples"] == 1

    # The warmup order's HOOK_RISK tag must NOT leak into hook_risk_orders
    # (which is meant to mirror the total_orders/valid_count population).
    assert o["hook_risk_orders"] == 0

    # So total_orders_ex_hook_risk/valid_samples_ex_hook_risk must equal
    # total_orders/valid_count exactly (the only order in that population is
    # clean), NOT total_orders - 1 (which the pre-fix bug would have produced).
    assert o["total_orders_ex_hook_risk"] == o["total_orders"] == 1
    assert o["valid_samples_ex_hook_risk"] == o["valid_samples"] == 1
    assert o["valid_ratio_ex_hook_risk"] == 1.0


def test_daily_report_surfaces_skipped_non_order_files(tmp_path: Path):
    """R20-DISCOVER: test that daily_report build_report and render_markdown
    correctly surface skipped_non_order_files without inflating total_orders."""
    session_dir = tmp_path / "sess_with_skipped"
    session_dir.mkdir()
    order = {
        "schema_version": "r16-shadow0/1.0",
        "target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2",
        "venue_cheap": "v2", "venue_expensive": "v2",
        "detected_at_utc": 10.0, "quote_completed_at_utc": 10.0,
        "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
        "ru_degrade_level_at_detection": 0, "warmup": False,
    }
    closing = {"target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2", "detected_at_utc": 10.0, "verdict": "WIN", "closing_block_number": 101}
    _write_minimal_session(session_dir, [order], [closing])

    # Inject stats_snapshots.jsonl and arbplan_verify.jsonl into the session dir
    (session_dir / "stats_snapshots.jsonl").write_text(
        json.dumps({"schema_version": "r18-run-summary/1.0", "elapsed_s": 300.0, "stats": {}}) + "\n",
        encoding="utf-8",
    )
    (session_dir / "arbplan_verify.jsonl").write_text(
        json.dumps({"decode_ok": True, "rpc_class": "OK_PROFIT"}) + "\n",
        encoding="utf-8",
    )

    report = build_report(session_dir)
    assert report["orders"]["total_orders"] == 1
    assert report["files"]["skipped_non_order_files"] == ["arbplan_verify.jsonl", "stats_snapshots.jsonl"]
    md = render_markdown(report)
    assert "skipped_non_order_files: arbplan_verify.jsonl, stats_snapshots.jsonl" in md


def test_daily_report_includes_gate2_strict_metrics(tmp_path: Path):
    """R20-G2STRICT: daily_report must include G2-STRICT key metrics and markdown section."""
    session_dir = tmp_path / "sess_g2_strict"
    session_dir.mkdir()
    order = {
        "schema_version": "r16-shadow0/1.0",
        "target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2",
        "venue_cheap": "v2", "venue_expensive": "v2",
        "detected_at_utc": 10.0, "quote_completed_at_utc": 10.0,
        "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
        "ru_degrade_level_at_detection": 0, "warmup": False,
        "est_net_profit_usd": 15.0, "gas_cost_usd": 1.0, "gas_source": "test",
    }
    closing = {"target_block": 100, "pool_cheap": "0xpool1", "pool_expensive": "0xpool2", "detected_at_utc": 10.0, "verdict": "WIN", "closing_block_number": 102}
    _write_minimal_session(session_dir, [order], [closing])
    (session_dir / "block_arrivals.jsonl").write_text(
        json.dumps({"block_number": 100, "source": "block_clock", "arrival_utc": 10.0}) + "\n"
        + json.dumps({"block_number": 101, "source": "block_clock", "arrival_utc": 10.1}) + "\n"
        + json.dumps({"block_number": 102, "source": "block_clock", "arrival_utc": 10.2}) + "\n",
        encoding="utf-8",
    )

    report = build_report(session_dir)
    assert "gate2_strict" in report
    g2 = report["gate2_strict"]
    assert g2["standard"] == "G2-STRICT"
    assert "profit_to_cost_multiple" in g2
    assert "ex_top5_multiple" in g2
    assert "win_cluster_count" in g2
    assert "median_check" in g2
    assert "verdict" in g2
    assert g2["win_cluster_count"] == 1
    assert g2["profit_to_cost_multiple"] == 15.0

    md = render_markdown(report)
    assert "Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms)" in md
    assert "全部簇利润/成本比" in md
    assert "去Top5后利润/成本比" in md
    assert "WIN 触发簇数量" in md
    assert "中位数检查" in md

