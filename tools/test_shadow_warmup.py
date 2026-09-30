#!/usr/bin/env python3
"""
tools/test_shadow_warmup.py -- R19-RU: unit tests for the "warm-up" signal/
order flag (a signal detected before eth_price_usd/base_fee_wei were known)
and its wiring through:

  - tools.shadow.pipeline.SignalPipeline._try_signal (sets signal.warmup,
    counts PipelineStats.signals_warmup)
  - tools.shadow.pipeline.SignalPipeline._finalize_quote_result (carries
    signal.warmup onto the written ShadowOrder.warmup)
  - tools.shadow.daily_report.build_report (excludes warmup orders from the
    valid-sample headline entirely -- a separate bucket, never pooled with
    the level0/degraded split)

Uses the SAME monkeypatch-judge_pair/quote_signal/compute_net_profit_usd
fixture pattern as tools/test_shadow_governor_integration.py, since a real
on-chain log needs full pool ABIs/network RPC neither of which is available
in a zero-network test.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional, Tuple

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import USDG_ADDR
from tools.shadow import daily_report
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter


def _setup_pipeline_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    eth_price_usd: Optional[float],
    base_fee_wei: Optional[int],
) -> Tuple[SignalPipeline, AtomicRotatingJsonlWriter, Path]:
    """Same fixture shape as test_shadow_governor_integration.py's
    _setup_pipeline_fixture -- judge_pair/quote_signal/
    compute_net_profit_usd/build_exec_sim_arb_v4_calldata are all
    monkeypatched to deterministic synthetic objects, so this test exercises
    ONLY the warmup wiring, never real detection/quoting math."""
    tok0 = USDG_ADDR
    tok1 = "0x" + "2" * 40
    pair = (min(tok0, tok1), max(tok0, tok1))
    pool_a = "0x" + "a" * 40
    pool_b = "0x" + "b" * 40

    watchlist: Dict[str, Dict[str, Any]] = {
        pool_a: {"token0": tok0, "token1": tok1, "usd_volume": 50000.0, "fee": 3000, "is_v3": True},
        pool_b: {"token0": tok0, "token1": tok1, "usd_volume": 60000.0, "fee": 3000, "is_v3": True},
    }

    out_file = tmp_path / "shadow_orders.jsonl"
    writer = AtomicRotatingJsonlWriter(out_file)
    client = SimpleNamespace()
    config = PipelineConfig(
        base_fee_wei=base_fee_wei, eth_price_usd=eth_price_usd, run_mode="test", run_id="test_run",
    )
    pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=config)

    state_a = SimpleNamespace(pool=pool_a, pair=pair, block_number=123456)
    state_b = SimpleNamespace(pool=pool_b, pair=pair, block_number=123456)
    pipeline.store.states[pool_b] = state_b
    monkeypatch.setattr(pipeline.store, "update_from_log", lambda log, received_monotonic_ns=0: state_a)

    fake_signal = SimpleNamespace(
        pool_cheap=pool_a, pool_expensive=pool_b, block_number=123456, pair=pair,
        gap_bps=25.0, hurdle_bps=5.0, excess_bps=20.0,
    )
    monkeypatch.setattr("tools.shadow.pipeline.judge_pair", lambda **kwargs: fake_signal)

    fake_quote = SimpleNamespace(
        ok=True, tok_quote=tok0, tok_base=tok1, direction="zero_for_one",
        size_quote_units=10**18, model_cheap="v3", model_expensive="v3",
    )
    monkeypatch.setattr("tools.shadow.pipeline.quote_signal", lambda **kwargs: fake_quote)

    # Deliberately succeeds REGARDLESS of eth_price_usd -- isolates the
    # warmup-flag wiring (set purely from config state AT DETECTION time)
    # from sizing.compute_net_profit_usd's OWN real MISSING_ETH_PRICE
    # behavior, which tools/test_shadow_sizing.py already covers directly.
    fake_net = SimpleNamespace(
        ok=True, net_profit_usd=15.0, gross_profit_usd=20.0, gas_cost_usd=5.0, tax_cost_usd=0.0,
        size_asset=tok0, flashloan_cap_wei=10**19, within_flashloan_cap=True,
    )
    monkeypatch.setattr("tools.shadow.pipeline.compute_net_profit_usd", lambda **kwargs: fake_net)
    monkeypatch.setattr("tools.shadow.pipeline.build_exec_sim_arb_v4_calldata", lambda **kwargs: "0xdeadbeef")

    return pipeline, writer, out_file


def test_signal_detected_with_eth_price_none_is_marked_warmup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pipeline, writer, out_file = _setup_pipeline_fixture(
        tmp_path, monkeypatch, eth_price_usd=None, base_fee_wei=25_000_000_000,
    )
    fake_log = {"address": "0x" + "a" * 40, "blockHash": "0xabc"}
    orders = pipeline.handle_log(fake_log, received_monotonic_ns=0)

    assert pipeline.stats.signals_detected == 1
    assert pipeline.stats.signals_warmup == 1
    assert len(orders) == 1
    assert orders[0].warmup is True

    writer.close()
    lines = [json.loads(line) for line in out_file.read_text(encoding="utf-8").strip().splitlines()]
    assert lines[0]["warmup"] is True


def test_signal_detected_with_base_fee_none_is_warmup_and_no_order_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """base_fee_wei is None also marks warmup=True (either market ref being
    unknown counts) -- but here _finalize_quote_result's OWN pre-existing
    base_fee_wei-is-None early return means no ShadowOrder gets written at
    all (see PipelineStats.signals_warmup's docstring: "guaranteed to either
    fail quoting ... or be dropped before a ShadowOrder is ever written").
    signals_warmup is still counted either way."""
    pipeline, writer, out_file = _setup_pipeline_fixture(
        tmp_path, monkeypatch, eth_price_usd=2500.0, base_fee_wei=None,
    )
    fake_log = {"address": "0x" + "a" * 40, "blockHash": "0xabc"}
    orders = pipeline.handle_log(fake_log, received_monotonic_ns=0)

    assert pipeline.stats.signals_detected == 1
    assert pipeline.stats.signals_warmup == 1
    assert orders == []
    assert pipeline.stats.shadow_orders_written == 0
    writer.close()


def test_signal_detected_with_known_market_refs_is_not_warmup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pipeline, writer, out_file = _setup_pipeline_fixture(
        tmp_path, monkeypatch, eth_price_usd=2500.0, base_fee_wei=25_000_000_000,
    )
    fake_log = {"address": "0x" + "a" * 40, "blockHash": "0xabc"}
    orders = pipeline.handle_log(fake_log, received_monotonic_ns=0)

    assert pipeline.stats.signals_warmup == 0
    assert len(orders) == 1
    assert orders[0].warmup is False
    writer.close()


# ---------------------------------------------------------------------------
# daily_report.py: warmup orders excluded from the valid-sample headline
# ---------------------------------------------------------------------------

def _write_order(path: Path, **fields: Any) -> None:
    base = {
        "schema_version": "r16-shadow0/1.0",
        "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
        "tax_model": "CONSERVATIVE_BOTH_LEGS", "ru_degrade_level_at_detection": 0,
        "detected_at_utc": 1000.0, "quote_completed_at_utc": 1000.1, "warmup": False,
    }
    base.update(fields)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(base) + "\n")


def _write_closing(path: Path, **fields: Any) -> None:
    base = {"verdict": "WIN", "reason_code": None}
    base.update(fields)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(base) + "\n")


def test_daily_report_excludes_warmup_orders_from_valid_sample_headline(tmp_path: Path):
    orders_path = tmp_path / "shadow_orders.jsonl"
    closing_path = tmp_path / "shadow_orders.live_reconcile.jsonl"

    _write_order(
        orders_path, warmup=True, pool_cheap="0xA", pool_expensive="0xB",
        target_block=100, detected_at_utc=1000.0,
    )
    _write_closing(closing_path, pool_cheap="0xA", pool_expensive="0xB", target_block=100, detected_at_utc=1000.0)

    _write_order(
        orders_path, warmup=False, pool_cheap="0xC", pool_expensive="0xD",
        target_block=200, detected_at_utc=2000.0,
    )
    _write_closing(closing_path, pool_cheap="0xC", pool_expensive="0xD", target_block=200, detected_at_utc=2000.0)

    run_summary = {"schema_version": "r18-run-summary/1.0", "stats": {"signals_warmup": 3}}
    (tmp_path / "run_summary.json").write_text(json.dumps(run_summary), encoding="utf-8")

    report = daily_report.build_report(tmp_path)

    # The warmup order is EXCLUDED from total_orders/valid_samples entirely
    # -- the denominator, not just the numerator, drops it.
    assert report["orders"]["total_orders"] == 1
    assert report["orders"]["valid_samples"] == 1
    assert report["orders"]["total_orders_level0"] == 1
    assert report["orders"]["valid_samples_level0"] == 1

    # ... but it IS visible in its own separate bucket.
    assert report["orders"]["total_orders_warmup"] == 1
    assert report["orders"]["valid_samples_warmup"] == 1
    assert report["orders"]["valid_ratio_warmup"] == 1.0

    assert report["signals"]["signals_warmup"] == 3


def test_daily_report_warmup_bucket_empty_when_no_warmup_orders(tmp_path: Path):
    orders_path = tmp_path / "shadow_orders.jsonl"
    closing_path = tmp_path / "shadow_orders.live_reconcile.jsonl"
    _write_order(orders_path, warmup=False, pool_cheap="0xC", pool_expensive="0xD", target_block=200, detected_at_utc=2000.0)
    _write_closing(closing_path, pool_cheap="0xC", pool_expensive="0xD", target_block=200, detected_at_utc=2000.0)

    report = daily_report.build_report(tmp_path)
    assert report["orders"]["total_orders_warmup"] == 0
    assert report["orders"]["valid_samples_warmup"] == 0
    assert report["orders"]["valid_ratio_warmup"] == 0.0
    assert report["orders"]["total_orders"] == 1


# ---------------------------------------------------------------------------
# Q1 review of PR #65: PipelineStats.eth_price_never_set
# ---------------------------------------------------------------------------

def _minimal_pipeline(tmp_path: Path, eth_price_usd, eth_price_warmup_timeout_seconds=120.0):
    writer = AtomicRotatingJsonlWriter(tmp_path / "shadow_orders.jsonl")
    config = PipelineConfig(
        base_fee_wei=1, eth_price_usd=eth_price_usd, run_mode="test", run_id="test_run",
        eth_price_warmup_timeout_seconds=eth_price_warmup_timeout_seconds,
    )
    return SignalPipeline(watchlist={}, client=SimpleNamespace(), writer=writer, config=config)


def test_eth_price_never_set_flags_after_timeout_elapses(tmp_path: Path):
    pipeline = _minimal_pipeline(tmp_path, eth_price_usd=None, eth_price_warmup_timeout_seconds=120.0)
    start = pipeline._start_monotonic

    pipeline._maybe_check_eth_price_warmup_timeout(now_monotonic=start + 60.0)
    assert pipeline.stats.eth_price_never_set is False

    pipeline._maybe_check_eth_price_warmup_timeout(now_monotonic=start + 121.0)
    assert pipeline.stats.eth_price_never_set is True


def test_eth_price_never_set_stays_false_once_price_is_known(tmp_path: Path):
    pipeline = _minimal_pipeline(tmp_path, eth_price_usd=2500.0, eth_price_warmup_timeout_seconds=120.0)
    start = pipeline._start_monotonic
    pipeline._maybe_check_eth_price_warmup_timeout(now_monotonic=start + 500.0)
    assert pipeline.stats.eth_price_never_set is False


def test_eth_price_never_set_disabled_when_timeout_non_positive(tmp_path: Path):
    pipeline = _minimal_pipeline(tmp_path, eth_price_usd=None, eth_price_warmup_timeout_seconds=0.0)
    start = pipeline._start_monotonic
    pipeline._maybe_check_eth_price_warmup_timeout(now_monotonic=start + 10_000.0)
    assert pipeline.stats.eth_price_never_set is False


def test_eth_price_never_set_recovering_price_after_flag_does_not_clear_it(tmp_path: Path):
    """Sticky by design (see the method's own docstring: logs ONCE) -- a
    later price becoming known does not retroactively un-flag a session that
    already spent time unable to price anything."""
    pipeline = _minimal_pipeline(tmp_path, eth_price_usd=None, eth_price_warmup_timeout_seconds=120.0)
    start = pipeline._start_monotonic
    pipeline._maybe_check_eth_price_warmup_timeout(now_monotonic=start + 121.0)
    assert pipeline.stats.eth_price_never_set is True

    pipeline.config.eth_price_usd = 2500.0
    pipeline._maybe_check_eth_price_warmup_timeout(now_monotonic=start + 200.0)
    assert pipeline.stats.eth_price_never_set is True  # stays flagged


def test_eth_price_never_set_is_written_into_run_summary_stats(tmp_path: Path):
    pipeline = _minimal_pipeline(tmp_path, eth_price_usd=None, eth_price_warmup_timeout_seconds=120.0)
    start = pipeline._start_monotonic
    pipeline._maybe_check_eth_price_warmup_timeout(now_monotonic=start + 200.0)
    summary = pipeline.stats_summary()
    assert summary["stats"]["eth_price_never_set"] is True
