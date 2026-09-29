#!/usr/bin/env python3
"""
tools/test_shadow_c4c5_review_fixes.py -- PR #60 Q1 review fixes:
  1. ru_degrade_level_at_detection stamped on every ShadowOrder (and on a
     dropped-stale signal's own jsonl line) from the RU-degradation ladder's
     level at the exact moment the signal was detected -- and bucketed
     SEPARATELY (never silently pooled) by tools/shadow/sensitivity.py and
     tools/shadow/daily_report.py.
  2. tax_model="CONSERVATIVE_BOTH_LEGS" recorded on every order.
No real network access anywhere in this file.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.rh_tax_probe_cache import _empty_cache, put_tax_result
from tools.shadow import daily_report, sensitivity
from tools.shadow.pipeline import PipelineConfig, SignalPipeline, TAX_MODEL_CONSERVATIVE_BOTH_LEGS
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, ShadowOrder

V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
V2_TAX_PROBE_RULE_VERSION = 1


def test_shadow_order_defaults():
    order = ShadowOrder()
    assert order.ru_degrade_level_at_detection == 0
    assert order.tax_model == TAX_MODEL_CONSERVATIVE_BOTH_LEGS == "CONSERVATIVE_BOTH_LEGS"


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str, log_index: str = "0x0") -> Dict[str, Any]:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {
        "address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
        "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": log_index,
        "blockHash": "0x" + "ab" * 32,
    }


def _encode_successful_roundtrip(size_usdg: int, direction: int, leg1_out: int, leg2_out: int, gross_profit_usdg: int) -> str:
    fields = [size_usdg, direction, leg1_out, leg2_out, gross_profit_usdg & (2**256 - 1), 1, 1]
    return "0x" + "".join(f.to_bytes(32, "big").hex() for f in fields)


class _FakeClient:
    def call_raw(self, method, params):
        assert method == "eth_call"
        return {"ok": True, "result": _encode_successful_roundtrip(1_000_000, 1, 10**18, 1_000_000, 5_000_000)}


def _v2_meta(pool: str, factory: str) -> Dict[str, Any]:
    return {"pool": pool, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30, "factory": factory,
            "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}


@pytest.fixture(autouse=True)
def _stub_quoter_bytecode(monkeypatch):
    monkeypatch.setattr("tools.shadow.quote.get_quoter_bytecode", lambda *_a, **_kw: "0x600160015b")


def _build_pipeline(tmp_path: Path):
    factory = "0x" + "f1" * 20
    v2_fee_table = {factory: {"fee_numerator": 5, "fee_denominator": 10_000, "source": "test", "verified": True}}
    pool_cheap = "0x" + "c1" * 20
    pool_exp = "0x" + "e1" * 20
    watchlist = {pool_cheap: _v2_meta(pool_cheap, factory), pool_exp: _v2_meta(pool_exp, factory)}
    tax_cache = _empty_cache()
    for pool in (pool_cheap, pool_exp):
        put_tax_result(tax_cache, WETH_ADDR, "V2_PAIR", pool, V2_TAX_PROBE_RULE_VERSION,
                        {"status": "OK", "sent": 1_000_000, "received": 999_500, "deficit_bps": 5.0})
    config = PipelineConfig(
        eth_price_usd=2000.0, base_fee_wei=1, run_mode="live", run_id="test",
        min_net_profit_usd=0.0, v2_fee_table=v2_fee_table, tax_probe_cache=tax_cache,
        fetch_closing_tx_sender=False, market_refs_refresh_interval_seconds=0.0,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=_FakeClient(), writer=writer, config=config)
    return pipeline, writer, pool_cheap, pool_exp


def test_order_stamps_ru_degrade_level_at_detection_zero_when_healthy(tmp_path: Path):
    pipeline, writer, pool_cheap, pool_exp = _build_pipeline(tmp_path)
    assert pipeline._ru_degrade_level == 0
    pipeline.handle_log(_sync_log(pool_cheap, 100, 10 * 10**18, 20_000 * 10**6, "0xa"), 0)
    orders = pipeline.handle_log(_sync_log(pool_exp, 100, 10 * 10**18, 20_200 * 10**6, "0xb"), 0)
    writer.close()
    assert len(orders) == 1
    assert orders[0].ru_degrade_level_at_detection == 0
    assert orders[0].tax_model == "CONSERVATIVE_BOTH_LEGS"


def test_order_stamps_ru_degrade_level_at_detection_when_degraded(tmp_path: Path):
    pipeline, writer, pool_cheap, pool_exp = _build_pipeline(tmp_path)
    # Force the ladder to level 2 (as _maybe_apply_ru_degradation would once
    # the hourly RU budget is exhausted) WITHOUT touching the RU budget
    # machinery itself -- this test is about the ORDER stamping, which is
    # covered separately from budget-exhaustion mechanics (see
    # test_shadow_ru_degradation.py).
    pipeline._apply_degrade_level(2)
    pipeline._ru_degrade_level = 2
    pipeline.handle_log(_sync_log(pool_cheap, 100, 10 * 10**18, 20_000 * 10**6, "0xa"), 0)
    orders = pipeline.handle_log(_sync_log(pool_exp, 100, 10 * 10**18, 20_200 * 10**6, "0xb"), 0)
    writer.close()
    assert len(orders) == 1
    assert orders[0].ru_degrade_level_at_detection == 2


def test_dropped_stale_signal_jsonl_carries_ru_degrade_level(tmp_path: Path):
    factory = "0x" + "f1" * 20
    v2_fee_table = {factory: {"fee_numerator": 5, "fee_denominator": 10_000, "source": "test", "verified": True}}
    pool_cheap = "0x" + "c1" * 20
    pool_exp = "0x" + "e1" * 20
    watchlist = {pool_cheap: _v2_meta(pool_cheap, factory), pool_exp: _v2_meta(pool_exp, factory)}
    signals_path = tmp_path / "signals.jsonl"
    config = PipelineConfig(
        eth_price_usd=2000.0, base_fee_wei=1, run_mode="live", run_id="test",
        min_net_profit_usd=0.0, v2_fee_table=v2_fee_table, max_quote_lag_blocks=0,
        signals_jsonl_path=signals_path,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")

    class _NoOpClient:
        def call_raw(self, method, params):
            raise AssertionError("a DROPPED_STALE signal must never reach eth_call")

    pipeline = SignalPipeline(watchlist=watchlist, client=_NoOpClient(), writer=writer, config=config)
    pipeline._apply_degrade_level(1)
    pipeline._ru_degrade_level = 1
    pipeline.on_new_head(105, 0)  # feed_head far ahead -> lag > max_quote_lag_blocks=0
    pipeline.handle_log(_sync_log(pool_cheap, 100, 10 * 10**18, 20_000 * 10**6, "0xa"), 0)
    pipeline.handle_log(_sync_log(pool_exp, 100, 10 * 10**18, 20_200 * 10**6, "0xb"), 0)
    writer.close()
    pipeline.close()

    lines = [json.loads(line) for line in signals_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0]["status"] == "DROPPED_STALE"
    assert lines[0]["ru_degrade_level_at_detection"] == 1


def _order(level: int, verdict: str = "WIN") -> tuple:
    quote_completed_at = 1000.0 + level
    closing_block = 105 if verdict == "WIN" else 95
    order = {
        "schema_version": "r16-shadow0/1.0",
        "pool_cheap": "0xc", "pool_expensive": "0xe", "target_block": 100, "detected_at_utc": quote_completed_at,
        "quote_completed_at_utc": quote_completed_at, "lag_blocks_at_quote": 0, "tax_status": "KNOWN",
        "fee_status": "VERIFIED", "venue_cheap": "v2", "venue_expensive": "v2",
        "ru_degrade_level_at_detection": level,
    }
    closing = {
        "pool_cheap": "0xc", "pool_expensive": "0xe", "target_block": 100, "detected_at_utc": quote_completed_at,
        "quote_completed_at_utc": quote_completed_at, "closing_block_number": closing_block,
        "verdict": verdict, "reason_code": None,
    }
    # The block-arrival entry that pins THIS order's estimated submit block:
    # strictly before closing_block for a WIN, strictly after it for a LOSE
    # -- arriving shortly (20ms) after this order's own quote_completed_at
    # (well past its 12ms planned_submit_at).
    est_block = closing_block - 1 if verdict == "WIN" else closing_block + 1
    arrival = {"block_number": est_block, "source": "block_clock", "arrival_utc": quote_completed_at + 0.02}
    return order, closing, arrival


def test_sensitivity_buckets_level0_and_degraded_separately(tmp_path: Path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    win0 = _order(0, "WIN")
    lose1 = _order(1, "LOSE")
    orders = [win0[0], lose1[0]]
    closings = [win0[1], lose1[1]]
    arrivals = [win0[2], lose1[2]]
    (run_dir / "shadow_orders.jsonl").write_text(
        "\n".join(json.dumps(o) for o in orders) + "\n", encoding="utf-8",
    )
    (run_dir / "shadow_orders.live_reconcile.jsonl").write_text(
        "\n".join(json.dumps(c) for c in closings) + "\n", encoding="utf-8",
    )
    (run_dir / "block_arrivals.jsonl").write_text(
        "\n".join(json.dumps(a) for a in arrivals) + "\n", encoding="utf-8",
    )
    run_data = sensitivity.load_run_data(run_dir)
    results = sensitivity.compute_sensitivity(run_data, (12.0,))
    r = results["12.0"]
    # Headline (level 0) must show ONLY the level-0 order's verdict.
    assert r["per_order"]["WIN"] == 1
    assert r["per_order"]["LOSE"] == 0
    # Degraded bucket must show ONLY the degraded order's verdict --
    # NEVER pooled into the headline above.
    assert r["per_order_degraded"]["LOSE"] == 1
    assert r["per_order_degraded"]["WIN"] == 0
    # Pooled "all" view shows both.
    assert r["per_order_all"]["WIN"] == 1
    assert r["per_order_all"]["LOSE"] == 1
    assert r["buckets"]["ru_degrade_level"]["0"]["WIN"] == 1
    assert r["buckets"]["ru_degrade_level"]["1"]["LOSE"] == 1


def test_daily_report_valid_ratio_level0_vs_degraded(tmp_path: Path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    win0 = _order(0, "WIN")
    lose1 = _order(1, "LOSE")
    orders = [win0[0], lose1[0]]
    closings = [win0[1], lose1[1]]
    arrivals = [win0[2], lose1[2]]
    (run_dir / "shadow_orders.jsonl").write_text(
        "\n".join(json.dumps(o) for o in orders) + "\n", encoding="utf-8",
    )
    (run_dir / "shadow_orders.live_reconcile.jsonl").write_text(
        "\n".join(json.dumps(c) for c in closings) + "\n", encoding="utf-8",
    )
    (run_dir / "block_arrivals.jsonl").write_text(
        "\n".join(json.dumps(a) for a in arrivals) + "\n", encoding="utf-8",
    )
    report = daily_report.build_report(run_dir)
    o = report["orders"]
    assert o["total_orders_level0"] == 1
    assert o["valid_samples_level0"] == 1
    assert o["valid_ratio_level0"] == 1.0
    assert o["total_orders_degraded"] == 1
    assert o["valid_samples_degraded"] == 1
    assert o["valid_ratio_degraded"] == 1.0
    assert o["total_orders"] == 2
    assert o["valid_samples"] == 2
