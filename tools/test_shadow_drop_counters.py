#!/usr/bin/env python3
"""
tools/test_shadow_drop_counters.py -- zero-network unit tests for R20 drop
counters and selection bias reporting in tools/shadow/pipeline.py and
tools/shadow/daily_report.py.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import asdict
from pathlib import Path

import pytest

import tools.shadow.pipeline as pipeline_mod
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.daily_report import build_report, render_markdown
from tools.shadow.pipeline import (
    PipelineConfig,
    PipelineStats,
    SignalPipeline,
    pool_type_bucket_for_pair,
    pool_venue_label,
    utc_hour_key,
)
from tools.shadow.quote import QuoteResult
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter

POOL_A = "0x" + "a1" * 20
POOL_B = "0x" + "b2" * 20
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"


class _UnusedClient:
    def call_raw(self, method, params):  # pragma: no cover
        raise AssertionError("should never be reached -- quote_signal is monkeypatched")


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str, log_index: int = 0) -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {
        "address": pool,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(block_number),
        "transactionHash": tx_hash,
        "logIndex": hex(log_index),
        "blockHash": "0x" + "ab" * 32,
    }


def _ok_quote() -> QuoteResult:
    return QuoteResult(
        ok=True,
        reason="OK",
        size_quote_units=10**18,
        direction=0,
        leg1_out=10**18,
        leg2_out=10**18,
        gross_profit_quote_units=10**16,
        tok_quote=USDG_ADDR,
        tok_base=WETH_ADDR,
        tok_quote_decimals=6,
    )


def _fire_signal(pipeline: SignalPipeline, target_block: int) -> list:
    pipeline.handle_log(
        _sync_log(POOL_A, target_block, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"),
        0,
    )
    return pipeline.handle_log(
        _sync_log(POOL_B, target_block, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"),
        0,
    )


def test_pool_venue_label_and_pair_bucketing():
    meta_v2 = {"is_v3": False, "is_v4": False}
    meta_v3 = {"is_v3": True, "is_v4": False}
    meta_v4_clean = {"is_v3": False, "is_v4": True, "hooks": "0x" + "00" * 20}
    meta_v4_zero_short = {"is_v3": False, "is_v4": True, "hooks": "0x0"}
    meta_v4_hooked = {"is_v3": False, "is_v4": True, "hooks": "0x" + "12" * 20}

    assert pool_venue_label(meta_v2) == "v2"
    assert pool_venue_label(meta_v3) == "v3"
    assert pool_venue_label(meta_v4_clean) == "v4"
    assert pool_venue_label(meta_v4_zero_short) == "v4"
    assert pool_venue_label(meta_v4_hooked) == "v4h"
    assert pool_venue_label(None) == "unknown"
    assert pool_venue_label({}) == "unknown"

    # Bucketing is sorted by venue label and joined with "/"
    assert pool_type_bucket_for_pair(meta_v2, meta_v3) == "v2/v3"
    assert pool_type_bucket_for_pair(meta_v3, meta_v2) == "v2/v3"
    assert pool_type_bucket_for_pair(meta_v3, meta_v4_clean) == "v3/v4"
    assert pool_type_bucket_for_pair(meta_v4_clean, meta_v3) == "v3/v4"
    assert pool_type_bucket_for_pair(meta_v2, meta_v4_hooked) == "v2/v4h"
    assert pool_type_bucket_for_pair(meta_v4_hooked, meta_v2) == "v2/v4h"
    assert pool_type_bucket_for_pair(meta_v4_clean, meta_v4_hooked) == "v4/v4h"
    assert pool_type_bucket_for_pair(meta_v4_hooked, meta_v4_hooked) == "v4h/v4h"


def test_pool_venue_label_hook_risk_matches_classify_v4_hook():
    """
    Adversarial-review fix: pool_venue_label's 'v4h' bucket must agree with
    tools.rh_radar_rollup.classify_v4_hook's HOOK_RISK/CLEAN/UNKNOWN_HOOKS
    classification for EVERY hooks-field value, not just well-formed ones --
    otherwise the drop-selection-bias report's 'v4h' bucket silently drifts
    from what the offline S2 gate tooling actually tags HOOK_RISK, exactly
    the live/offline drift PR #80 (a4a1028) fixed for --exclude-hooked-v4's
    own hooks-field parser. Mirrors
    test_shadow_watchlist.test_v4_hooks_field_status_matches_classify_v4_hook's
    case battery, including the previously-mishandled "" / whitespace-only /
    non-hex cases that tools.shadow.local_state.v4_hooks_nonzero gets wrong
    (it fails open to "hooked" for anything not in its own narrow zero-value
    set, e.g. "" or "   " or "not-an-address").
    """
    from tools.rh_radar_rollup import classify_v4_hook

    cases = [
        "0x" + "00" * 20, "0x0", "0", "", "   ", None, "not-an-address",
        "0x" + "12" * 20, "0x" + "34" * 19 + "01", "0x",
        "0X0000000000000000000000000000000000000000",
    ]
    for hooks_val in cases:
        meta = {"is_v4": True, "is_v3": False}
        if hooks_val is not None:
            meta["hooks"] = hooks_val
        label = pool_venue_label(meta)
        assert label in ("v4", "v4h")

        registry = {"0xp": {"is_v4": True, **({"hooks": hooks_val} if hooks_val is not None else {})}}
        gate_status = classify_v4_hook("0xp", "uniswap_v4", registry)
        expected_label = "v4h" if gate_status == "HOOK_RISK" else "v4"
        assert label == expected_label, (
            f"hooks={hooks_val!r}: pool_venue_label says {label!r} but "
            f"gate_check's classify_v4_hook says {gate_status!r} (expected label {expected_label!r})"
        )


def test_utc_hour_key_format():
    hr = utc_hour_key(1790632800.0)  # 2026-09-28T22:00:00Z
    assert hr == "2026-09-28T22"
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}$", utc_hour_key())


def test_pipeline_stats_additive_keys():
    stats = PipelineStats()
    d = asdict(stats)
    for k in (
        "signals_detected_by_type",
        "signals_dropped_stale_by_type",
        "signals_dropped_queue_full_by_type",
        "orders_written_by_type",
        "signals_dropped_stale_by_hour",
        "signals_dropped_queue_full_by_hour",
    ):
        assert k in d
        assert d[k] == {}


def test_pipeline_sync_order_and_stale_drop_counters(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    monkeypatch.setattr(pipeline_mod, "utc_hour_key", lambda ts=None: "2026-09-29T04")

    # Watchlist with v2 and v4h
    watchlist = {
        POOL_A: {
            "pool": POOL_A,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "fee": 30,
            "is_v3": False,
            "is_v4": False,
            "usd_volume": 1_000_000.0,
        },
        POOL_B: {
            "pool": POOL_B,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "fee": 30,
            "is_v3": False,
            "is_v4": True,
            "hooks": "0x" + "ab" * 20,
            "tickSpacing": 60,
            "usd_volume": 1_000_000.0,
        },
    }

    snap_path = tmp_path / "stats_snapshots.jsonl"
    config = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1,
        run_mode="live",
        run_id="t",
        min_net_profit_usd=-1e18,
        max_quote_lag_blocks=2,
        stats_snapshot_path=snap_path,
        stats_snapshot_interval_seconds=1.0,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=_UnusedClient(), writer=writer, config=config)

    # 1. Non-stale signal -> order written
    orders = _fire_signal(pipeline, 100)
    assert len(orders) == 1
    assert pipeline.stats.signals_detected == 1
    assert pipeline.stats.signals_detected_by_type == {"v2/v4h": 1}
    assert pipeline.stats.shadow_orders_written == 1
    assert pipeline.stats.orders_written_by_type == {"v2/v4h": 1}
    assert pipeline.stats.signals_dropped_stale == 0
    assert pipeline.stats.signals_dropped_stale_by_type == {}

    # 2. Advance head to 110, then fire single log at block 105 (lag = 5 > 2) -> dropped stale
    pipeline.on_new_head(110, 0)
    orders2 = pipeline.handle_log(
        _sync_log(POOL_A, 105, reserve0=10_000 * 10**18, reserve1=22_000_000 * 10**6, tx_hash="0xc"),
        0,
    )
    assert len(orders2) == 0
    assert pipeline.stats.signals_detected == 2
    assert pipeline.stats.signals_detected_by_type == {"v2/v4h": 2}
    assert pipeline.stats.signals_dropped_stale == 1
    assert pipeline.stats.signals_dropped_stale_by_type == {"v2/v4h": 1}
    assert pipeline.stats.signals_dropped_stale_by_hour == {"2026-09-29T04": 1}
    assert pipeline.stats.orders_written_by_type == {"v2/v4h": 1}

    # Verify stats_summary() and stats_snapshots carry the new counters
    summary = pipeline.stats_summary()
    assert summary["stats"]["signals_detected_by_type"] == {"v2/v4h": 2}
    assert summary["stats"]["signals_dropped_stale_by_type"] == {"v2/v4h": 1}
    assert summary["stats"]["signals_dropped_stale_by_hour"] == {"2026-09-29T04": 1}
    assert summary["stats"]["orders_written_by_type"] == {"v2/v4h": 1}

    snap = pipeline.write_stats_snapshot()
    assert snap is not None
    assert snap["stats"]["signals_dropped_stale_by_type"] == {"v2/v4h": 1}

    writer.close()
    pipeline.close()


def test_pipeline_async_queue_full_and_dequeue_stale_counters(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_mod, "utc_hour_key", lambda ts=None: "2026-09-29T05")
    block_worker = threading.Event()
    worker_started = threading.Event()

    def blocking_quote_signal(**kw):
        worker_started.set()
        block_worker.wait(timeout=5.0)
        return _ok_quote()

    monkeypatch.setattr(pipeline_mod, "quote_signal", blocking_quote_signal)

    watchlist = {
        POOL_A: {
            "pool": POOL_A,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "fee": 30,
            "is_v3": True,
            "is_v4": False,
            "usd_volume": 1_000_000.0,
        },
        POOL_B: {
            "pool": POOL_B,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "fee": 30,
            "is_v3": False,
            "is_v4": True,
            "hooks": "0x0",
            "tickSpacing": 60,
            "usd_volume": 1_000_000.0,
        },
    }

    config = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1,
        run_mode="live",
        run_id="t",
        min_net_profit_usd=-1e18,
        async_quoting=True,
        quote_worker_threads=1,
        quote_queue_maxsize=1,
        max_quote_lag_blocks=2,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=_UnusedClient(), writer=writer, config=config)

    try:
        # 1st signal enters worker thread and blocks
        _fire_signal(pipeline, 1000)
        assert worker_started.wait(timeout=2.0)

        # 2nd signal fills the queue (maxsize=1)
        _fire_signal(pipeline, 2000)

        # 3rd signal overflows the queue -> queue_full drop
        _fire_signal(pipeline, 3000)

        assert pipeline.stats.signals_detected == 5
        assert pipeline.stats.signals_detected_by_type == {"v3/v4": 5}
        assert pipeline.stats.signals_dropped_queue_full == 3
        assert pipeline.stats.signals_dropped_queue_full_by_type == {"v3/v4": 3}
        assert pipeline.stats.signals_dropped_queue_full_by_hour == {"2026-09-29T05": 3}

        # Now advance chain head to 2010 BEFORE releasing worker so the queued 2nd signal
        # (at block 2000) becomes stale upon dequeue (2010 - 2000 = 10 > 2)
        pipeline.on_new_head(2010, 0)
        block_worker.set()

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and (
            pipeline.stats.shadow_orders_written < 1 or pipeline.stats.signals_dropped_stale < 1
        ):
            pipeline.pump_quote_results()
            time.sleep(0.01)

        assert pipeline.stats.shadow_orders_written == 1
        assert pipeline.stats.orders_written_by_type == {"v3/v4": 1}
        assert pipeline.stats.signals_dropped_stale == 1
        assert pipeline.stats.signals_dropped_stale_by_type == {"v3/v4": 1}
        assert pipeline.stats.signals_dropped_stale_by_hour == {"2026-09-29T05": 1}
    finally:
        block_worker.set()
        pipeline.close()
        writer.close()


def test_daily_report_drop_selection_bias_section(tmp_path):
    run_dir = tmp_path / "session"
    run_dir.mkdir(parents=True)

    # Write minimal shadow_orders.jsonl and closing_verdicts.jsonl
    (run_dir / "shadow_orders.jsonl").write_text("", encoding="utf-8")
    (run_dir / "closing_verdicts.jsonl").write_text("", encoding="utf-8")

    # Write run_summary.json with known bucket distribution
    run_summary = {
        "schema_version": "r18-run-summary/1.0",
        "stats": {
            "signals_detected": 100,
            "signals_dropped_stale": 30,
            "signals_dropped_queue_full": 20,
            "shadow_orders_written": 50,
            "signals_detected_by_type": {"v2/v3": 60, "v3/v4h": 40},
            "signals_dropped_stale_by_type": {"v2/v3": 15, "v3/v4h": 15},
            "signals_dropped_queue_full_by_type": {"v2/v3": 5, "v3/v4h": 15},
            "orders_written_by_type": {"v2/v3": 40, "v3/v4h": 10},
            "signals_dropped_stale_by_hour": {"2026-09-29T04": 30},
            "signals_dropped_queue_full_by_hour": {"2026-09-29T04": 20},
        },
    }
    (run_dir / "run_summary.json").write_text(json.dumps(run_summary), encoding="utf-8")

    report = build_report(run_dir)
    bias = report["drop_selection_bias"]

    assert bias["total_signals"] == 100
    assert bias["total_stale_drops"] == 30
    assert bias["total_queue_full_drops"] == 20
    assert bias["total_orders"] == 50

    # v2/v3: signals share = 60%, orders share = 40/50 = 80%, diff = 20.0 pp
    # v3/v4h: signals share = 40%, orders share = 10/50 = 20%, diff = 20.0 pp
    assert bias["max_absolute_share_diff_pp"] == 20.0

    b_v2v3 = bias["by_bucket"]["v2/v3"]
    assert b_v2v3["signals_share"] == 0.6
    assert b_v2v3["stale_drops_share"] == 0.5
    assert b_v2v3["queue_full_drops_share"] == 0.25
    assert b_v2v3["orders_share"] == 0.8
    assert b_v2v3["abs_share_diff_orders_signals_pp"] == 20.0

    b_v3v4h = bias["by_bucket"]["v3/v4h"]
    assert b_v3v4h["signals_share"] == 0.4
    assert b_v3v4h["stale_drops_share"] == 0.5
    assert b_v3v4h["queue_full_drops_share"] == 0.75
    assert b_v3v4h["orders_share"] == 0.2
    assert b_v3v4h["abs_share_diff_orders_signals_pp"] == 20.0

    md = render_markdown(report)
    assert "## 丢弃选择偏差" in md
    assert "最大绝对份额偏差 (orders vs signals): 20.00 pp" in md
    assert "| v2/v3 | 60 | 60.00% | 15 | 50.00% | 5 | 25.00% | 40 | 80.00% | 20.00 |" in md
    assert "| v3/v4h | 40 | 40.00% | 15 | 50.00% | 15 | 75.00% | 10 | 20.00% | 20.00 |" in md
    assert "| 2026-09-29T04 | 30 | 20 |" in md
