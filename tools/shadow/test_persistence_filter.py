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
    # Check that persistence drop keys are NOT in summary stats when off (preserves baseline shape, kills N21)
    pers_keys = [
        "signals_dropped_pair_persistence",
        "signals_dropped_pair_persistence_low",
        "signals_dropped_pair_persistence_unknown",
        "signals_dropped_pair_persistence_by_reason",
        "signals_dropped_pair_persistence_by_type",
        "signals_dropped_pair_persistence_by_hour",
        "pair_persistence_lookups",
        "pair_persistence_hits",
        "pair_persistence_unknown_allowed",
        "pair_persistence_unknown_dropped",
        "pair_persistence_insufficient_allowed",
        "persistence_key_mismatch_suspected",
    ]
    for k in pers_keys:
        assert k not in res["stats"], f"Key {k} leaked into stats when filter is disabled"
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
    for k in pers_keys:
        assert k not in res_no_file["stats"]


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
    assert res_drop["pipeline"].stats.pair_persistence_unknown_dropped == 1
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
    assert res_drop["pipeline"].stats.pair_persistence_unknown_dropped == 1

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


def test_cli_argument_validation(tmp_path: Path):
    """Verify validate_persistence_args errors on invalid CLI input and enforces MAJOR-2."""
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

    # MAJOR-2: Thresholds configured without --pair-persistence-file MUST error
    args_no_file_p50 = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                                     "--max-runtime-seconds", "1", "--cu-budget", "1",
                                     "--min-pair-persist-p50-blocks", "5"])
    with pytest.raises(SystemExit):
        validate_persistence_args(p, args_no_file_p50)

    args_no_file_le1 = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                                     "--max-runtime-seconds", "1", "--cu-budget", "1",
                                     "--max-pair-close-le1-frac", "0.5"])
    with pytest.raises(SystemExit):
        validate_persistence_args(p, args_no_file_le1)

    args_no_file_drop = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                                      "--max-runtime-seconds", "1", "--cu-budget", "1",
                                      "--pair-persist-unknown", "drop"])
    with pytest.raises(SystemExit):
        validate_persistence_args(p, args_no_file_drop)

    # MAJOR-2: Also verify for live engine parser
    from tools.live.engine import build_engine_parser
    ep = build_engine_parser()
    ep_args_no_file = ep.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                                     "--secrets-file", "s", "--max-runtime-seconds", "1", "--cu-budget", "1",
                                     "--tax-cache", "t",
                                     "--min-pair-persist-p50-blocks", "5"])
    with pytest.raises(SystemExit):
        validate_persistence_args(ep, ep_args_no_file)

    # Default arguments (no thresholds, unknown allow, no file) -> Valid
    args_default = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                                 "--max-runtime-seconds", "1", "--cu-budget", "1"])
    validate_persistence_args(p, args_default)

    # Create dummy table file for testing
    tbl_file = tmp_path / "valid_table.json"
    tbl_file.write_text("{}", encoding="utf-8")

    # MINOR-B: --pair-persistence-file provided without active threshold MUST error
    args_file_only = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                                   "--max-runtime-seconds", "1", "--cu-budget", "1",
                                   "--pair-persistence-file", str(tbl_file)])
    with pytest.raises(SystemExit):
        validate_persistence_args(p, args_file_only)

    args_file_only_allow = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                                         "--max-runtime-seconds", "1", "--cu-budget", "1",
                                         "--pair-persist-unknown", "allow",
                                         "--pair-persistence-file", str(tbl_file)])
    with pytest.raises(SystemExit):
        validate_persistence_args(p, args_file_only_allow)

    # Negative max age hours MUST error
    args_neg_age = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                                 "--max-runtime-seconds", "1", "--cu-budget", "1",
                                 "--pair-persistence-max-age-hours", "-1.0"])
    with pytest.raises(SystemExit):
        validate_persistence_args(p, args_neg_age)

    # Valid arguments with existing file and active threshold
    args_ok = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                            "--max-runtime-seconds", "1", "--cu-budget", "1",
                            "--min-pair-persist-p50-blocks", "5", "--max-pair-close-le1-frac", "0.5",
                            "--pair-persist-unknown", "drop",
                            "--pair-persistence-file", str(tbl_file)])
    validate_persistence_args(p, args_ok)  # should not raise


def test_p50_boundary_exact_equal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Mutant P08 killer: p50 == min_pair_persist_p50_blocks MUST NOT be dropped."""
    table = _make_table(p50=5.0, close_le1=0.1)
    res = _run_signal_test(
        tmp_path / "p50_boundary",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 5,
        },
    )
    assert len(res["orders"]) == 1
    assert res["stats"]["signals_dropped_pair_persistence"] == 0


def test_le1_boundary_exact_equal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Mutant P09 killer: close_le1_frac == max_pair_close_le1_frac MUST NOT be dropped."""
    table = _make_table(p50=10.0, close_le1=0.4)
    res = _run_signal_test(
        tmp_path / "le1_boundary",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "max_pair_close_le1_frac": 0.4,
        },
    )
    assert len(res["orders"]) == 1
    assert res["stats"]["signals_dropped_pair_persistence"] == 0


def test_enabled_with_unknown_drop_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Mutant P11 killer: when thresholds are default (p50=0, le1=1.0) but unknown=drop with table, filter MUST be enabled."""
    table = {}  # Pair not in table
    res = _run_signal_test(
        tmp_path / "unknown_drop_only",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 0,
            "max_pair_close_le1_frac": 1.0,
            "pair_persist_unknown": "drop",
        },
    )
    assert res["pipeline"].pair_persistence_enabled is True
    assert len(res["orders"]) == 0
    assert res["stats"]["signals_dropped_pair_persistence"] == 1
    assert res["stats"]["signals_dropped_pair_persistence_unknown"] == 1


def test_by_reason_counter_incremented(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Mutant P13 killer: signals_dropped_pair_persistence_by_reason counter MUST be incremented."""
    table = _make_table(p50=1.0)
    res = _run_signal_test(
        tmp_path / "by_reason",
        monkeypatch,
        {
            "pair_persistence_table": table,
            "min_pair_persist_p50_blocks": 5,
        },
    )
    assert len(res["orders"]) == 0
    p = res["pipeline"]
    assert p.stats.signals_dropped_pair_persistence_by_reason.get("PAIR_PERSISTENCE_LOW") == 1


def test_run_summary_persistence_block_not_written_when_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Mutant P16 killer: run_session MUST NOT write pair_persistence block in run_summary.json when filter is disabled."""
    from types import SimpleNamespace
    import tools.shadow.runner as runner_mod

    reg_file = tmp_path / "reg.json"
    reg_file.write_text("{}", encoding="utf-8")
    liq_file = tmp_path / "liq.json"
    liq_file.write_text("{}", encoding="utf-8")
    sec_file = tmp_path / "sec.json"
    sec_file.write_text("{}", encoding="utf-8")
    out_file = tmp_path / "out.jsonl"
    summary_path = tmp_path / "run_summary.json"

    args = runner_mod.build_parser().parse_args([
        "--registry-file", str(reg_file),
        "--liquidity-state-file", str(liq_file),
        "--out", str(out_file),
        "--secrets-file", str(sec_file),
        "--max-runtime-seconds", "1",
        "--cu-budget", "1",
        "--eth-price-usd", "2700.0",
        "--block-clock", "newheads",
    ])

    monkeypatch.setattr(runner_mod, "build_runtime_watchlist", lambda *a, **kw: ({}, {"after_prune": {"pricing_ref_pools": 1}}))
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    monkeypatch.setattr(runner_mod, "load_default_gas_estimate", lambda *a, **kw: (150000, "default"))
    monkeypatch.setattr(runner_mod, "load_provider_config", lambda *a, **kw: SimpleNamespace(ws_url="ws://127.0.0.1:8546"))

    class FakeClient:
        request_count = 0
        def stats(self):
            return {}

    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: FakeClient())

    class FakeFeed:
        message_counts = {}
        async def run_forever(self, max_runtime_seconds=None):
            pass
        def is_alive(self):
            return True
        def stats(self):
            return {}
        def health(self):
            return {"healthy": True}

    monkeypatch.setattr(runner_mod, "WsFeedRunner", lambda *a, **kw: FakeFeed())

    ret = runner_mod.run_session(args, hooks=runner_mod.SessionHooks(on_started=lambda p, l: None))
    assert ret == 0
    assert summary_path.is_file()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert "pair_persistence" not in summary, "pair_persistence must NOT be present in run_summary when filter is disabled"


def test_major3_observability_counters_and_suspected_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    MAJOR-3:
    Verify lookups, hits, unknown_allowed, unknown_dropped, insufficient_allowed counters,
    and suspected key mismatch warning / flag when lookups >= 200 and hits == 0.
    """
    table_hit = _make_table(p50=10.0, close_le1=0.1)
    res_hit = _run_signal_test(
        tmp_path / "hit_obs",
        monkeypatch,
        {
            "pair_persistence_table": table_hit,
            "min_pair_persist_p50_blocks": 5,
        },
    )
    p_hit = res_hit["pipeline"]
    assert p_hit.stats.pair_persistence_lookups == 1
    assert p_hit.stats.pair_persistence_hits == 1
    assert p_hit.stats.pair_persistence_unknown_allowed == 0
    assert p_hit.stats.pair_persistence_insufficient_allowed == 0
    assert p_hit.stats.persistence_key_mismatch_suspected is False

    # Insufficient pair allowed
    table_insuf = _make_table(p50=10.0, close_le1=0.1, insufficient=True, n=2)
    res_insuf = _run_signal_test(
        tmp_path / "insuf_obs",
        monkeypatch,
        {
            "pair_persistence_table": table_insuf,
            "min_pair_persist_p50_blocks": 5,
            "pair_persist_unknown": "allow",
        },
    )
    p_insuf = res_insuf["pipeline"]
    assert p_insuf.stats.pair_persistence_hits == 1
    assert p_insuf.stats.pair_persistence_insufficient_allowed == 1
    assert p_insuf.stats.pair_persistence_unknown_allowed == 0

    # Unknown pair allowed (empty table)
    res_unk_allow = _run_signal_test(
        tmp_path / "unk_allow_obs",
        monkeypatch,
        {
            "pair_persistence_table": {},
            "min_pair_persist_p50_blocks": 5,
            "pair_persist_unknown": "allow",
        },
    )
    p_unk = res_unk_allow["pipeline"]
    assert p_unk.stats.pair_persistence_hits == 0
    assert p_unk.stats.pair_persistence_unknown_allowed == 1

    # Suspected mismatch: emulate 200 lookups with 0 hits on empty table
    mock_signal = MagicMock()
    mock_signal.pool_cheap = "0x" + "11" * 20
    mock_signal.pool_expensive = "0x" + "22" * 20

    for _ in range(199):
        p_unk._check_pair_persistence(mock_signal)
    assert p_unk.stats.pair_persistence_lookups == 200
    assert p_unk.stats.pair_persistence_hits == 0
    assert p_unk.stats.persistence_key_mismatch_suspected is True


def test_run_summary_persistence_block_written_when_enabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Mutants N18, N19, N20 killers: run_session writes exact values into run_summary.json pair_persistence."""
    from types import SimpleNamespace
    import tools.shadow.runner as runner_mod

    reg_file = tmp_path / "reg.json"
    reg_file.write_text("{}", encoding="utf-8")
    liq_file = tmp_path / "liq.json"
    liq_file.write_text("{}", encoding="utf-8")
    sec_file = tmp_path / "sec.json"
    sec_file.write_text("{}", encoding="utf-8")
    out_file = tmp_path / "out.jsonl"
    summary_path = tmp_path / "run_summary.json"

    tbl_file = tmp_path / "table.json"
    tbl_data = {
        "_meta": {
            "generated_at_utc": "2026-10-04T12:00:00Z",
            "source_max_block": 12345,
        },
        "pairs": {
            PAIR_KEY: {
                "duration_p50": 10.0,
                "close_le1_frac": 0.1,
                "p_duration_le1": 0.1,
                "insufficient": False,
                "censored_long_frac": 0.0,
            }
        },
    }
    tbl_file.write_text(json.dumps(tbl_data), encoding="utf-8")

    args = runner_mod.build_parser().parse_args([
        "--registry-file", str(reg_file),
        "--liquidity-state-file", str(liq_file),
        "--out", str(out_file),
        "--secrets-file", str(sec_file),
        "--max-runtime-seconds", "1",
        "--cu-budget", "1",
        "--eth-price-usd", "2700.0",
        "--block-clock", "newheads",
        "--pair-persistence-file", str(tbl_file),
        "--min-pair-persist-p50-blocks", "5",
    ])

    monkeypatch.setattr(runner_mod, "build_runtime_watchlist", lambda *a, **kw: ({}, {"after_prune": {"pricing_ref_pools": 1}}))
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    monkeypatch.setattr(runner_mod, "load_default_gas_estimate", lambda *a, **kw: (150000, "default"))
    monkeypatch.setattr(runner_mod, "load_provider_config", lambda *a, **kw: SimpleNamespace(ws_url="ws://127.0.0.1:8546"))

    class FakeClient:
        request_count = 0
        def stats(self):
            return {}

    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: FakeClient())

    class FakeFeed:
        message_counts = {}
        async def run_forever(self, max_runtime_seconds=None):
            pass
        def is_alive(self):
            return True
        def stats(self):
            return {}
        def health(self):
            return {"healthy": True}

    monkeypatch.setattr(runner_mod, "WsFeedRunner", lambda *a, **kw: FakeFeed())

    def _on_started(pipeline, loop):
        # Simulate lookups, hits, and mismatch flag
        mock_sig = MagicMock()
        mock_sig.pool_cheap = POOL_A
        mock_sig.pool_expensive = POOL_B
        pipeline._check_pair_persistence(mock_sig)
        assert pipeline.stats.pair_persistence_lookups == 1
        assert pipeline.stats.pair_persistence_hits == 1

        # Simulate key mismatch to test N20
        pipeline.stats.persistence_key_mismatch_suspected = True

    ret = runner_mod.run_session(args, hooks=runner_mod.SessionHooks(on_started=_on_started))
    assert ret == 0
    assert summary_path.is_file()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert "pair_persistence" in summary
    pers = summary["pair_persistence"]

    # Strict value assertions (killing N18, N19, N20)
    assert pers["lookups"] == 1, f"Expected lookups==1, got {pers['lookups']}"
    assert pers["hits"] == 1, f"Expected hits==1, got {pers['hits']}"
    assert pers["persistence_key_mismatch_suspected"] is True, f"Expected suspected==True, got {pers['persistence_key_mismatch_suspected']}"
    assert pers["unknown_allowed"] == 0
    assert pers["unknown_dropped"] == 0
    assert pers["insufficient_allowed"] == 0
    assert pers["generated_at_utc"] == "2026-10-04T12:00:00Z"
    assert pers["source_max_block"] == 12345


def test_load_persistence_table_shape_validation(tmp_path: Path):
    """MINOR-D: load_persistence_table validates entry shape and rejects non-dict, bad numeric, or non-dict root (N30)."""
    from tools.persistence_table import load_persistence_table

    # 1. Non-dict root (list) -> raises ValueError (kills N30)
    p_list = tmp_path / "tbl_list.json"
    p_list.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ValueError, match="expected dict"):
        load_persistence_table(p_list)

    # 2. Non-dict entry value -> raises ValueError
    p_bad_val = tmp_path / "tbl_bad_val.json"
    p_bad_val.write_text(json.dumps({"0x11:0x22": "not a dict"}), encoding="utf-8")
    with pytest.raises(ValueError, match="expected dict"):
        load_persistence_table(p_bad_val)

    # 3. Numeric field is string -> raises ValueError
    p_str_num = tmp_path / "tbl_str_num.json"
    p_str_num.write_text(json.dumps({"0x11:0x22": {"duration_p50": "10.0"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="expected finite float/int"):
        load_persistence_table(p_str_num)

    # 4. Numeric field is bool -> raises ValueError
    p_bool_num = tmp_path / "tbl_bool_num.json"
    p_bool_num.write_text(json.dumps({"0x11:0x22": {"duration_p50": True}}), encoding="utf-8")
    with pytest.raises(ValueError, match="expected finite float/int"):
        load_persistence_table(p_bool_num)

    # 5. Numeric field is NaN -> raises ValueError
    p_nan_num = tmp_path / "tbl_nan_num.json"
    p_nan_num.write_text(json.dumps({"0x11:0x22": {"duration_p50": float("nan")}}), encoding="utf-8")
    with pytest.raises(ValueError, match="non-finite value"):
        load_persistence_table(p_nan_num)

    # 6. Numeric field is inf -> raises ValueError
    p_inf_num = tmp_path / "tbl_inf_num.json"
    p_inf_num.write_text(json.dumps({"0x11:0x22": {"close_le1_frac": float("inf")}}), encoding="utf-8")
    with pytest.raises(ValueError, match="non-finite value"):
        load_persistence_table(p_inf_num)

    # 7. Boolean field is string -> raises ValueError
    p_bad_bool = tmp_path / "tbl_bad_bool.json"
    p_bad_bool.write_text(json.dumps({"0x11:0x22": {"insufficient": "yes"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid boolean value"):
        load_persistence_table(p_bad_bool)


def test_backward_compatibility_old_and_new_meta_format(tmp_path: Path):
    """MINOR-E: Seamlessly load legacy dict format and new meta format."""
    from tools.persistence_table import load_persistence_table

    # Old format: flat key -> dict
    old_file = tmp_path / "old.json"
    old_file.write_text(json.dumps({
        PAIR_KEY: {
            "duration_p50": 10.0,
            "close_le1_frac": 0.2,
            "insufficient": False,
        }
    }), encoding="utf-8")
    tbl_old, sha_old = load_persistence_table(old_file)
    assert PAIR_KEY in tbl_old
    assert tbl_old.meta == {}

    # New format: {"_meta": ..., "pairs": ...}
    new_file = tmp_path / "new.json"
    new_file.write_text(json.dumps({
        "_meta": {
            "generated_at_utc": "2026-10-04T12:00:00Z",
            "source_max_block": 99999,
        },
        "pairs": {
            PAIR_KEY: {
                "duration_p50": 10.0,
                "close_le1_frac": 0.2,
                "insufficient": False,
            }
        }
    }), encoding="utf-8")
    tbl_new, sha_new = load_persistence_table(new_file)
    assert PAIR_KEY in tbl_new
    assert tbl_new.meta["generated_at_utc"] == "2026-10-04T12:00:00Z"
    assert tbl_new.meta["source_max_block"] == 99999


def test_pair_persistence_max_age_hours(tmp_path: Path):
    """MINOR-E: --pair-persistence-max-age-hours validates table freshness against generated_at_utc."""
    p = build_parser()
    f = tmp_path / "old_table.json"
    f.write_text(json.dumps({
        "_meta": {
            "generated_at_utc": "2020-01-01T00:00:00Z",
        },
        "pairs": {
            PAIR_KEY: {"duration_p50": 10.0}
        }
    }), encoding="utf-8")

    # Table is years old, max-age 24 hours -> must error
    args_stale = p.parse_args(["--registry-file", "x", "--liquidity-state-file", "y", "--out", "o",
                               "--max-runtime-seconds", "1", "--cu-budget", "1",
                               "--pair-persistence-file", str(f),
                               "--min-pair-persist-p50-blocks", "5",
                               "--pair-persistence-max-age-hours", "24.0"])
    with pytest.raises(SystemExit):
        validate_persistence_args(p, args_stale)


def test_engine_main_calls_persistence_validation(tmp_path: Path, capsys: pytest.CaptureFixture):
    """Mutant N25 killer: engine.main must call validate_persistence_args."""
    from tools.live.engine import main
    r = tmp_path / "r.json"; r.write_text("{}", encoding="utf-8")
    l = tmp_path / "l.json"; l.write_text("{}", encoding="utf-8")
    s = tmp_path / "s.json"; s.write_text("{}", encoding="utf-8")
    tax = tmp_path / "tax.json"; tax.write_text("{}", encoding="utf-8")
    o = tmp_path / "out.jsonl"
    base = [
        "--registry-file", str(r),
        "--liquidity-state-file", str(l),
        "--out", str(o),
        "--secrets-file", str(s),
        "--tax-cache", str(tax),
        "--mode", "refuse",
        "--max-runtime-seconds", "1",
        "--cu-budget", "1",
    ]

    # 1. Invalid persistence arg -> validate_persistence_args must exit
    with pytest.raises(SystemExit):
        main(base + ["--min-pair-persist-p50-blocks", "-1"])
    out, err = capsys.readouterr()
    assert "--min-pair-persist-p50-blocks must be >= 0" in err

    # 2. Threshold configured without pair_persistence_file -> validate_persistence_args must exit
    with pytest.raises(SystemExit):
        main(base + ["--min-pair-persist-p50-blocks", "5"])
    out, err = capsys.readouterr()
    assert "configured without --pair-persistence-file" in err

    # 3. File provided without active threshold (MINOR-B) -> validate_persistence_args must exit
    dummy = tmp_path / "t.json"
    dummy.write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        main(base + ["--pair-persistence-file", str(dummy)])
    out, err = capsys.readouterr()
    assert "provided without active threshold" in err



