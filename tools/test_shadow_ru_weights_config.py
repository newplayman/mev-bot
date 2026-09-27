#!/usr/bin/env python3
"""
tools/test_shadow_ru_weights_config.py -- R19-RU: zero-network unit tests
for tools/shadow/ru_meter.py's config/chainstack_ru_weights.toml loading
(load_ru_weights) and RuMeter's per-instance weights override, plus
tools/shadow/pipeline.py's PipelineConfig.ru_weights/ru_weights_default
wiring (the --ru-weights-file plumbing tools/shadow/runner.py uses).
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.ru_meter import (
    CHAINSTACK_RU_WEIGHTS,
    DEFAULT_RU_WEIGHT,
    DEFAULT_RU_WEIGHTS_TOML_PATH,
    RuMeter,
    load_ru_weights,
    ru_weight_for,
)
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter


def test_default_weights_toml_file_exists_and_loads():
    """The checked-in config/chainstack_ru_weights.toml is what
    CHAINSTACK_RU_WEIGHTS/DEFAULT_RU_WEIGHT are loaded from at import time."""
    assert DEFAULT_RU_WEIGHTS_TOML_PATH.exists()
    weights, default_weight = load_ru_weights(None)
    assert weights == CHAINSTACK_RU_WEIGHTS
    assert default_weight == DEFAULT_RU_WEIGHT


def test_default_weights_match_operator_accounting_convention():
    """R19-RU field evidence: the operator's handoff doc v11 accounts
    Chainstack as 1 RU per WS push / 1 RU per standard RPC request -- the
    80,000/hour budget was set in THAT unit. This pins the checked-in
    defaults to that convention so a future accidental edit back toward the
    old placeholder (eth_call=20 etc) is caught here."""
    for method in (
        "ws_log_push", "ws_new_head_push", "eth_subscribe",
        "eth_call", "eth_getLogs", "eth_blockNumber", "eth_getTransactionByHash", "eth_gasPrice",
    ):
        assert CHAINSTACK_RU_WEIGHTS[method] == 1
    assert DEFAULT_RU_WEIGHT == 1


def test_load_ru_weights_custom_file(tmp_path: Path):
    custom = tmp_path / "custom_weights.toml"
    custom.write_text(
        "[meta]\ndefault_weight = 7\n\n[weights]\neth_call = 42\nws_log_push = 3\n",
        encoding="utf-8",
    )
    weights, default_weight = load_ru_weights(custom)
    assert weights == {"eth_call": 42, "ws_log_push": 3}
    assert default_weight == 7
    assert ru_weight_for("eth_call", weights=weights, default_weight=default_weight) == 42
    assert ru_weight_for("some_other_method", weights=weights, default_weight=default_weight) == 7


def test_load_ru_weights_missing_explicit_file_raises(tmp_path: Path):
    missing = tmp_path / "does_not_exist.toml"
    with pytest.raises(FileNotFoundError):
        load_ru_weights(missing)


def test_load_ru_weights_missing_default_path_falls_back(monkeypatch):
    """path=None (the module's own default-path case) must NEVER raise --
    even a stripped-down checkout without config/chainstack_ru_weights.toml
    keeps working, via the in-code fallback (which mirrors that file's own
    convention exactly)."""
    import tools.shadow.ru_meter as ru_meter_mod

    monkeypatch.setattr(ru_meter_mod, "DEFAULT_RU_WEIGHTS_TOML_PATH", Path("/does/not/exist.toml"))
    weights, default_weight = ru_meter_mod.load_ru_weights(None)
    assert weights == ru_meter_mod._FALLBACK_WEIGHTS
    assert default_weight == ru_meter_mod._FALLBACK_DEFAULT_WEIGHT


def test_rumeter_uses_custom_weights_when_given():
    custom_weights = {"eth_call": 99}
    meter = RuMeter(out_path=None, weights=custom_weights, default_weight=5)
    cost = meter.record("eth_call", n=2)
    assert cost == 198
    other_cost = meter.record("some_unlisted_method")
    assert other_cost == 5


def test_rumeter_defaults_to_module_weights_when_none_given():
    meter = RuMeter(out_path=None)
    assert meter.record("eth_call") == CHAINSTACK_RU_WEIGHTS["eth_call"]


POOL_CHEAP = "0xcheap00000000000000000000000000000000"
POOL_EXP = "0xexp0000000000000000000000000000000000"
WATCHLIST = {
    POOL_CHEAP: {"token0": "0x1", "token1": "0x2", "fee": 30, "is_v3": False, "is_v4": False, "usd_volume": 100000.0},
    POOL_EXP: {"token0": "0x1", "token1": "0x2", "fee": 30, "is_v3": False, "is_v4": False, "usd_volume": 100000.0},
}


def test_pipeline_config_ru_weights_override_flows_into_ru_meter(tmp_path: Path):
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    custom_weights = {"eth_call": 1000}
    config = PipelineConfig(
        min_pool_usd_volume=1000.0, eth_price_usd=2000.0, base_fee_wei=1,
        cu_budget=None, run_mode="live", run_id="test",
        ru_budget_per_hour=None,  # degradation not under test here
        ru_weights=custom_weights, ru_weights_default=1000,
    )
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=object(), writer=writer, config=config)
    ru = pipeline.ru_meter.record("eth_call")
    assert ru == 1000
    ru2 = pipeline.ru_meter.record("some_unlisted_method")
    assert ru2 == 1000


def test_pipeline_config_defaults_to_module_ru_weights_when_unset(tmp_path: Path):
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    config = PipelineConfig(
        min_pool_usd_volume=1000.0, eth_price_usd=2000.0, base_fee_wei=1,
        cu_budget=None, run_mode="live", run_id="test", ru_budget_per_hour=None,
    )
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=object(), writer=writer, config=config)
    assert pipeline.ru_meter.record("eth_call") == CHAINSTACK_RU_WEIGHTS["eth_call"]
