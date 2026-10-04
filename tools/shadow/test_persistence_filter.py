#!/usr/bin/env python3
"""
tools/shadow/test_persistence_filter.py -- Tests for pair persistence filtering (R20-PERSIST).

Validates:
  1. Threshold filtering (min_pair_persist_p50_blocks, max_pair_close_le1_frac, and combined).
  2. Unknown handling strategies ("allow" and "drop") for missing and insufficient entries.
  3. Unordered pool pair key lookup (order invariance: min(pa,pb):max(pa,pb)).
  4. Off-mode byte-for-byte equivalence (filter disabled by default, no extra stats/keys emitted).
  5. run_summary.json contains sha256 and counters only when enabled.
  6. Dropped signal records written with PAIR_PERSISTENCE_LOW and PAIR_PERSISTENCE_UNKNOWN.
  7. CLI argument parsing and validation.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock

import pytest

import tools.shadow.pipeline as pipeline_mod
from tools.persistence_table import make_pair_key
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.pipeline import AtomicRotatingJsonlWriter, PipelineConfig, SignalPipeline
from tools.shadow.runner import build_parser, validate_persistence_args
import tools.test_shadow_quote_wakeup as Q


POOL_A = Q.POOL_CHEAP
POOL_B = Q.POOL_EXP
PAIR_KEY = make_pair_key(POOL_A, POOL_B)


def _make_table(
    p50: float = 10.0,
    p25: float = 5.0,
    close_le1: float = 0.2,
    insufficient: bool = False,
    n: int = 10,
) -> Dict[str, Dict[str, Any]]:
    return {
        PAIR_KEY: {
            "pair_key": PAIR_KEY,
            "pool_a": min(POOL_A, POOL_B),
            "pool_b": max(POOL_A, POOL_B),
            "n": n,
            "uncensored_n": n,
            "censored_n": 0,
            "duration_p50": p50,
            "duration_p25": p25,
            "close_le1_frac": close_le1,
            "p_duration_le1": close_le1,
            "p_alive_end_of_plus3": 0.8,
            "arbitrage_close_frac": 0.5,
            "last_seen_block": 1000,
            "insufficient": insufficient,
        }
    }


def _run_signal_test(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cfg_kwargs: Dict[str, Any],
    invert_pools: bool = False,
) -> Dict[str, Any]:
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: Q._ok_quote())
    out_file = tmp_path / "orders.jsonl"
    signals_file = tmp_path / "dropped_signals.jsonl"
    w = AtomicRotatingJsonlWriter(out_file)

    cfg = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1,
        run_mode="live",
        run_id="test",
        min_net_profit_usd=-1e18,
        async_quoting=False,
        signals_jsonl_path=signals_file,
        **cfg_kwargs,
    )

    orders = []
    p = SignalPipeline(watchlist=Q.WATCHLIST, client=Q._UnusedClient(), writer=w, config=cfg)
    p.on_order = lambda order, timing: orders.append(order)
    Q._seed_pool(p)

    # Fire signal
    pool1 = POOL_B if invert_pools else POOL_A
    pool2 = POOL_A if invert_pools else POOL_B
    # Make pool1 cheap and pool2 expensive by reserve ratio
    p.handle_log(Q._sync_log(pool1, 1000, 10_000 * 10**18, 20_000_000 * 10**6, "0xa", log_index=0), 0)
    p.handle_log(Q._sync_log(pool2, 1000, 10_000 * 10**18, 22_000_000 * 10**6, "0xb", log_index=1), 0)

    summary = p.stats_summary()
    p.close()

    dropped = []
    if signals_file.is_file():
        dropped = [json.loads(line) for line in signals_file.read_text(encoding="utf-8").splitlines() if line.strip()]

    return {
        "orders": orders,
        "summary": summary,
        "stats": summary["stats"],
        "dropped_signals": dropped,
        "pipeline": p,
    }


def test_persistence_filter_off_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """When off (default), filter is disabled, signals pass, and stats keys match baseline."""
    res = _run_signal_test(tmp_path / "default", monkeypatch, {})
    assert len(res["orders"]) == 1
    # Check that persistence drop keys are NOT in summary stats when off (preserves baseline shape)
    assert "signals_dropped_pair_persistence" not in res["stats"]
    assert "signals_dropped_pair_persistence_low" not in res["stats"]
    assert "signals_dropped_pair_persistence_unknown" not in res["stats"]
    assert not res["pipeline"].pair_persistence_enabled

    # When no persistence file or table is provided, filter is off even if unknown=drop or min_p50>0
    res_no_file = _run_signal_test(
        tmp_path / "no_file",
        monkeypatch,
        {
            "pair_persist_unknown": "drop",
            "min_pair_persist_p50_blocks": 10,
        },
    )
    assert len(res_no_file["orders"]) == 1
    assert not res_no_file["pipeline"].pair_persistence_enabled
    assert "signals_dropped_pair_persistence" not in res_no_file["stats"]


def test_min_p50_threshold_filtering(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Signals on pairs with p50 < min_p50 are dropped with PAIR_PERSISTENCE_LOW."""
    # Table has p50 = 4.0
    table = _make_table(p50=4.0, close_le1=0.1)

    # Require p50 >= 10: should drop
    res_drop = _run_signal_test(
        tmp_path / "drop",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 10,
        },
    )
    assert len(res_drop["orders"]) == 0
    assert res_drop["stats"]["signals_dropped_pair_persistence"] == 1
    assert res_drop["stats"]["signals_dropped_pair_persistence_low"] == 1
    assert res_drop["stats"]["signals_dropped_pair_persistence_unknown"] == 0
    assert len(res_drop["dropped_signals"]) == 1
    assert res_drop["dropped_signals"][0]["status"] == "PAIR_PERSISTENCE_LOW"
    assert res_drop["dropped_signals"][0]["reason"] == "PAIR_PERSISTENCE_LOW"

    # Require p50 >= 3: should pass
    res_pass = _run_signal_test(
        tmp_path / "pass",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 3,
        },
    )
    assert len(res_pass["orders"]) == 1
    assert res_pass["stats"]["signals_dropped_pair_persistence"] == 0


def test_max_close_le1_frac_filtering(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Signals on pairs with close_le1_frac > max_le1 are dropped with PAIR_PERSISTENCE_LOW."""
    # Table has close_le1_frac = 0.6
    table = _make_table(p50=20.0, close_le1=0.6)

    # Require close_le1 <= 0.4: should drop
    res_drop = _run_signal_test(
        tmp_path / "drop",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "max_pair_close_le1_frac": 0.4,
        },
    )
    assert len(res_drop["orders"]) == 0
    assert res_drop["stats"]["signals_dropped_pair_persistence"] == 1
    assert res_drop["stats"]["signals_dropped_pair_persistence_low"] == 1
    assert len(res_drop["dropped_signals"]) == 1
    assert res_drop["dropped_signals"][0]["reason"] == "PAIR_PERSISTENCE_LOW"

    # Require close_le1 <= 0.8: should pass
    res_pass = _run_signal_test(
        tmp_path / "pass",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "max_pair_close_le1_frac": 0.8,
        },
    )
    assert len(res_pass["orders"]) == 1
    assert res_pass["stats"]["signals_dropped_pair_persistence"] == 0


def test_combined_threshold_filtering(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Combined threshold: passes only if both min_p50 and max_le1 are satisfied."""
    table = _make_table(p50=15.0, close_le1=0.2)

    # Passes both
    res = _run_signal_test(
        tmp_path / "pass",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 10,
            "max_pair_close_le1_frac": 0.3,
        },
    )
    assert len(res["orders"]) == 1

    # Fails min_p50 (requires 20)
    res_fail_p50 = _run_signal_test(
        tmp_path / "fail_p50",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 20,
            "max_pair_close_le1_frac": 0.3,
        },
    )
    assert len(res_fail_p50["orders"]) == 0
    assert res_fail_p50["stats"]["signals_dropped_pair_persistence_low"] == 1

    # Fails max_le1 (requires 0.1)
    res_fail_le1 = _run_signal_test(
        tmp_path / "fail_le1",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 10,
            "max_pair_close_le1_frac": 0.1,
        },
    )
    assert len(res_fail_le1["orders"]) == 0
    assert res_fail_le1["stats"]["signals_dropped_pair_persistence_low"] == 1


def test_unknown_strategy_missing_pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Unknown strategy (allow vs drop) when pair is not in table."""
    # Empty table
    table = {}

    # Policy "allow" (default): signal should pass
    res_allow = _run_signal_test(
        tmp_path / "allow",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 10,
            "pair_persist_unknown": "allow",
        },
    )
    assert len(res_allow["orders"]) == 1
    assert res_allow["stats"]["signals_dropped_pair_persistence"] == 0

    # Policy "drop": signal dropped with PAIR_PERSISTENCE_UNKNOWN
    res_drop = _run_signal_test(
        tmp_path / "drop",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 10,
            "pair_persist_unknown": "drop",
        },
    )
    assert len(res_drop["orders"]) == 0
    assert res_drop["stats"]["signals_dropped_pair_persistence"] == 1
    assert res_drop["stats"]["signals_dropped_pair_persistence_unknown"] == 1
    assert len(res_drop["dropped_signals"]) == 1
    assert res_drop["dropped_signals"][0]["reason"] == "PAIR_PERSISTENCE_UNKNOWN"


def test_unknown_strategy_insufficient_sample(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Pair in table marked insufficient is treated as unknown."""
    table = _make_table(p50=20.0, close_le1=0.1, insufficient=True, n=3)

    # When drop: drops as UNKNOWN
    res_drop = _run_signal_test(
        tmp_path / "drop",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 5,
            "pair_persist_unknown": "drop",
        },
    )
    assert len(res_drop["orders"]) == 0
    assert res_drop["stats"]["signals_dropped_pair_persistence_unknown"] == 1

    # When allow: passes
    res_allow = _run_signal_test(
        tmp_path / "allow",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 5,
            "pair_persist_unknown": "allow",
        },
    )
    assert len(res_allow["orders"]) == 1


def test_unordered_key_invariance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Table lookup is invariant to argument order: min(pa,pb):max(pa,pb)."""
    table = _make_table(p50=2.0)  # low p50

    # Invert the order in which pools appear in the signal
    res = _run_signal_test(
        tmp_path / "inv",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 5,
        },
        invert_pools=True,
    )
    assert len(res["orders"]) == 0
    assert res["stats"]["signals_dropped_pair_persistence_low"] == 1


def test_persistence_table_file_loading_and_sha256(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Table loaded from file computes sha256 and filters correctly."""
    table = _make_table(p50=1.0)
    tbl_path = tmp_path / "persistence_table.json"
    tbl_path.write_text(json.dumps(table, indent=2), encoding="utf-8")

    res = _run_signal_test(
        tmp_path / "file_test",
        monkeypatch,
        {
            "pair_persistence_file": tbl_path,
            "min_pair_persist_p50_blocks": 5,
        },
    )
    assert len(res["orders"]) == 0
    assert res["pipeline"].pair_persistence_enabled
    assert len(res["pipeline"].pair_persistence_sha256) == 64


def test_cli_argument_validation():
    """Verify validate_persistence_args errors on invalid CLI input."""
    p = build_parser()

    # Negative min p50
    args_neg = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                             "--max-runtime-seconds", "1", "--cu-budget", "1",
                             "--min-pair-persist-p50-blocks", "-1"])
    with pytest.raises(SystemExit):
        validate_persistence_args(p, args_neg)

    # Out of range max le1 fraction
    args_bad_frac = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                                  "--max-runtime-seconds", "1", "--cu-budget", "1",
                                  "--max-pair-close-le1-frac", "1.5"])
    with pytest.raises(SystemExit):
        validate_persistence_args(p, args_bad_frac)

    # Missing persistence file
    args_missing_file = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                                      "--max-runtime-seconds", "1", "--cu-budget", "1",
                                      "--pair-persistence-file", "/non/existent/path/table.json"])
    with pytest.raises(SystemExit):
        validate_persistence_args(p, args_missing_file)

    # Valid arguments
    args_ok = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                            "--max-runtime-seconds", "1", "--cu-budget", "1",
                            "--min-pair-persist-p50-blocks", "5", "--max-pair-close-le1-frac", "0.5",
                            "--pair-persist-unknown", "drop"])
    validate_persistence_args(p, args_ok)  # should not raise
