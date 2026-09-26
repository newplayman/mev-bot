#!/usr/bin/env python3
"""
tools/test_shadow_governor_integration.py -- Integration tests for Governor
risk gate wiring and ShadowOrder gas fields in tools.shadow.pipeline.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional, Tuple

import pytest

from tools.live.governor import Governor, GovernorConfig
from tools.radar_full_scanner import USDG_ADDR
from tools.shadow.pipeline import PipelineConfig, PipelineStats, SignalPipeline
from tools.shadow.quote import DEFAULT_MEDIAN_GAS_USED
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, ShadowOrder


def _setup_pipeline_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    governor: Optional[Governor] = None,
    base_fee_wei: int = 25_000_000_000,
) -> Tuple[SignalPipeline, AtomicRotatingJsonlWriter, Path]:
    """
    Constructs a minimal self-contained SignalPipeline and patches external
    detection, quoting, sizing, and calldata calls to return deterministic
    synthetic objects.

    Approach Rationale:
    We use monkeypatching for judge_pair, quote_signal, compute_net_profit_usd,
    and build_exec_sim_arb_v4_calldata instead of feeding real on-chain logs
    because real event logs require full pool contract ABIs and network RPCs,
    neither of which is available in zero-network sandbox test runs.
    This guarantees testing the exact pipeline wiring, ShadowOrder field
    construction, and Governor evaluation logic cleanly and deterministically.
    """
    # tok0 MUST be a real USDG/USDC/WETH address (not an arbitrary synthetic placeholder):
    # main's pair_is_priceable() gate (added by R16-OHIO-DIAG, #51) now filters any signal
    # whose pair contains none of those three BEFORE quote_signal/Governor ever run, so a
    # fully-synthetic pair would never reach the code this test exercises.
    tok0 = USDG_ADDR
    tok1 = "0x" + "2" * 40
    # pipeline.build_pair_index() canonicalizes each watchlist pair as (min(t0,t1), max(t0,t1))
    # (see tools/shadow/pipeline.py) -- mirror that here rather than assuming (tok0, tok1) is
    # already in that order, so this fixture's synthetic signal.pair actually matches the key
    # SignalPipeline.handle_log looks up in self.pair_index (otherwise the pool-index lookup
    # silently returns no counterparty pools and _try_signal is never even reached).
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
        base_fee_wei=base_fee_wei,
        eth_price_usd=2500.0,
        run_mode="test",
        run_id="test_run",
    )

    pipeline = SignalPipeline(
        watchlist=watchlist,
        client=client,
        writer=writer,
        config=config,
        governor=governor,
    )

    # Prime pool states so other_state in handle_log loop is present
    state_a = SimpleNamespace(pool=pool_a, pair=pair, block_number=123456)
    state_b = SimpleNamespace(pool=pool_b, pair=pair, block_number=123456)
    pipeline.store.states[pool_b] = state_b

    # Patch store.update_from_log to report updated state_a
    monkeypatch.setattr(pipeline.store, "update_from_log", lambda log, received_monotonic_ns=0: state_a)

    fake_signal = SimpleNamespace(
        pool_cheap=pool_a,
        pool_expensive=pool_b,
        block_number=123456,
        pair=pair,
        gap_bps=25.0,
        hurdle_bps=5.0,
        excess_bps=20.0,
    )
    monkeypatch.setattr("tools.shadow.pipeline.judge_pair", lambda **kwargs: fake_signal)

    fake_quote = SimpleNamespace(
        ok=True,
        tok_quote=tok0,
        tok_base=tok1,
        direction="zero_for_one",
        size_quote_units=10**18,
        model_cheap="v3",
        model_expensive="v3",
    )
    monkeypatch.setattr("tools.shadow.pipeline.quote_signal", lambda **kwargs: fake_quote)

    fake_net = SimpleNamespace(
        ok=True,
        net_profit_usd=15.0,
        gross_profit_usd=20.0,
        gas_cost_usd=5.0,
        tax_cost_usd=0.0,
        size_asset=tok0,
        flashloan_cap_wei=10**19,
        within_flashloan_cap=True,
    )
    monkeypatch.setattr("tools.shadow.pipeline.compute_net_profit_usd", lambda **kwargs: fake_net)

    monkeypatch.setattr("tools.shadow.pipeline.build_exec_sim_arb_v4_calldata", lambda **kwargs: "0xdeadbeef")

    return pipeline, writer, out_file


def _build_test_governor(tmp_path: Path, live_trading_env_flag: bool = False) -> Governor:
    kill_switch = tmp_path / "kill.switch"
    audit_log = tmp_path / "governor_audit.jsonl"
    config = GovernorConfig(
        live_trading_env_flag=live_trading_env_flag,
        live_trading_config_flag=False,
        max_borrow_wei_per_trade=10**18,
        max_gas_wei_per_trade=10**16,
        max_gas_wei_per_day=10**17,
        max_loss_usd_per_day=100.0,
        max_consecutive_failures=3,
        total_stop_loss_usd=500.0,
        stop_loss_baseline_usd=1000.0,
        kill_switch_file=kill_switch,
        audit_log_path=audit_log,
    )
    return Governor(config)


def test_shadow_order_gets_gas_fields_populated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Verifies that ShadowOrder populates gas_estimate_units with DEFAULT_MEDIAN_GAS_USED
    and gas_price_wei with the pipeline's configured base_fee_wei.
    """
    configured_base_fee = 33_000_000_000
    pipeline, writer, out_file = _setup_pipeline_fixture(
        tmp_path, monkeypatch, governor=None, base_fee_wei=configured_base_fee
    )

    fake_log = {"address": "0x" + "a" * 40, "blockHash": "0xabc"}
    orders = pipeline.handle_log(fake_log, received_monotonic_ns=0)

    assert len(orders) == 1
    order = orders[0]
    assert order.gas_estimate_units == DEFAULT_MEDIAN_GAS_USED
    assert order.gas_price_wei == configured_base_fee

    writer.close()
    lines = [json.loads(line) for line in out_file.read_text(encoding="utf-8").strip().splitlines()]
    assert len(lines) == 1
    assert lines[0]["gas_estimate_units"] == DEFAULT_MEDIAN_GAS_USED
    assert lines[0]["gas_price_wei"] == configured_base_fee


def test_governor_none_by_default_is_fully_backward_compatible(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Verifies that when governor=None (default), the pipeline executes without error,
    emits the shadow order, and leaves all governor stats at 0.
    """
    pipeline, writer, _ = _setup_pipeline_fixture(tmp_path, monkeypatch, governor=None)

    fake_log = {"address": "0x" + "a" * 40, "blockHash": "0xabc"}
    orders = pipeline.handle_log(fake_log, received_monotonic_ns=0)

    assert len(orders) == 1
    assert pipeline.stats.shadow_orders_written == 1
    assert pipeline.stats.governor_allowed == 0
    assert pipeline.stats.governor_rejected == 0
    assert pipeline.stats.governor_would_allow_if_live == 0
    assert pipeline.stats.governor_stopped == 0
    writer.close()


def test_governor_wired_increments_stats_on_reject(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Verifies that when a Governor is wired and rejects an order (live_trading_env_flag=False),
    pipeline.stats.governor_rejected is incremented while the ShadowOrder is still written
    unconditionally to disk (shadow write is NOT gated).
    """
    governor = _build_test_governor(tmp_path, live_trading_env_flag=False)
    pipeline, writer, _ = _setup_pipeline_fixture(tmp_path, monkeypatch, governor=governor)

    fake_log = {"address": "0x" + "a" * 40, "blockHash": "0xabc"}
    orders = pipeline.handle_log(fake_log, received_monotonic_ns=0)

    assert len(orders) == 1
    assert pipeline.stats.shadow_orders_written == 1
    assert pipeline.stats.governor_rejected == 1
    assert pipeline.stats.governor_allowed == 0
    writer.close()


def test_governor_does_not_mutate_shadow_order_stream_shape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Verifies that the presence of a Governor does not alter the schema or fields
    of the emitted ShadowOrder.
    """
    dir_a = tmp_path / "without_gov"
    dir_a.mkdir()
    pipeline_a, writer_a, file_a = _setup_pipeline_fixture(dir_a, monkeypatch, governor=None)

    dir_b = tmp_path / "with_gov"
    dir_b.mkdir()
    governor = _build_test_governor(dir_b, live_trading_env_flag=False)
    pipeline_b, writer_b, file_b = _setup_pipeline_fixture(dir_b, monkeypatch, governor=governor)

    fake_log = {"address": "0x" + "a" * 40, "blockHash": "0xabc"}
    orders_a = pipeline_a.handle_log(fake_log, received_monotonic_ns=0)
    orders_b = pipeline_b.handle_log(fake_log, received_monotonic_ns=0)
    writer_a.close()
    writer_b.close()

    assert len(orders_a) == 1 and len(orders_b) == 1
    dict_a = asdict(orders_a[0])
    dict_b = asdict(orders_b[0])

    assert set(dict_a.keys()) == set(dict_b.keys())

    json_a = json.loads(file_a.read_text(encoding="utf-8").strip().splitlines()[0])
    json_b = json.loads(file_b.read_text(encoding="utf-8").strip().splitlines()[0])
    assert set(json_a.keys()) == set(json_b.keys())
