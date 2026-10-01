#!/usr/bin/env python3
"""
tools/test_shadow_lpon_fix.py -- R20-LPON-FIX tests for the on-mode adversarial-review fixes:
  BLOCKER-1 estimate/decide exceptions are caught (fail-open), MAJOR-1 partial grids pass, MAJOR-2 per-direction
  margin, MAJOR-3 false-drop basis in analyze, MINORs (non-finite net, window age, CLI validation, pass counters after
  a real enqueue, off+audit population merge, double-mix split, sensitivity run_summary fallback) and the tests that
  kill the review's surviving mutants (M5, M6/M6b, M7, M15, M21, M22) plus one end-to-end test that does NOT mock
  _prescreen_estimate.
"""
from __future__ import annotations

import json
import math
import random
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

import tools.shadow.local_quote as lq
import tools.shadow.pipeline as pm
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.analyze_local_audit import compute_window_age_strata, parse_audit_file, render_markdown_report
from tools.shadow.local_quote import (
    LocalPrescreenResult,
    partial_grid_reason,
    prescreen_decide,
)
from tools.shadow.pipeline import PipelineConfig
from tools.shadow.quote import AMOUNT_GRID_USDG, QuoteResult
from tools.shadow.runner import build_parser, validate_prescreen_args
from tools.test_local_prescreen_audit import (
    POOL_A,
    POOL_B,
    _close,
    _fake_quote,
    _make_pipeline,
    _rows,
    _sync_log,
    _wait,
)
from tools.test_local_prescreen_on import _lpon_session

ARGS = ["--registry-file", "a", "--liquidity-state-file", "b", "--out", "c", "--max-runtime-seconds", "1",
        "--cu-budget", "1"]


def _ok_grid(sizes=(25, 100), dirs=(1, 2)) -> Dict[Any, Any]:
    return {(d, s * 10**6): (5, 1, 1, "OK") for d in dirs for s in sizes}


def _res(**kw: Any) -> LocalPrescreenResult:
    base = dict(ok=True, reason="OK", dir1_net_usd=-1.0, dir1_size_usd=25.0)
    base.update(kw)
    return LocalPrescreenResult(**base)


def _decide(res, **kw):
    kw.setdefault("min_net_profit_usd", 0.10)
    kw.setdefault("holdout_pct", 0.0)
    return prescreen_decide(res, **kw)


# ===========================================================================
# MAJOR-2 per-direction margin
# ===========================================================================
def test_each_direction_uses_its_own_margin_and_any_passing_direction_passes():
    # thr 0.10, m_abs 0.02, m_bps 5: dir1 size $25 -> margin 0.02 (needs net >= 0.08); dir2 size $1000 -> margin 0.50
    # (needs net >= -0.40). dir1 has the HIGHER net (0.07) but fails its own bar; dir2 (0.05) clears its own.
    res = _res(dir1_net_usd=0.07, dir1_size_usd=25.0, dir2_net_usd=0.05, dir2_size_usd=1000.0)
    dec, _h, net, margin, why = _decide(res)
    assert dec == "pass" and why == "OK"
    assert net == pytest.approx(0.05) and margin == pytest.approx(0.5)  # the PASSING direction's figures
    # drop only when BOTH directions miss their own bar
    res = _res(dir1_net_usd=0.07, dir1_size_usd=25.0, dir2_net_usd=-0.45, dir2_size_usd=1000.0)
    dec, _h, net, margin, why = _decide(res)
    assert dec == "drop" and net == pytest.approx(0.07) and margin == pytest.approx(0.02)
    assert why.startswith("LOCAL_NET_BELOW_THRESHOLD")
    # exact boundary of the direction's own bar passes (>=)
    assert _decide(_res(dir1_net_usd=0.08, dir1_size_usd=25.0))[0] == "pass"
    assert _decide(_res(dir1_net_usd=0.0799, dir1_size_usd=25.0))[0] == "drop"
    # a missing size falls back to best_size_usd, then to the absolute floor
    assert _decide(_res(dir1_net_usd=0.05, dir1_size_usd=None, best_size_usd=1000.0))[0] == "pass"


# ===========================================================================
# MAJOR-1 partial grid
# ===========================================================================
def test_partial_grid_reason_classifies_local_only_vs_real_failures():
    ok = (5, 1, 1, "OK")
    fail = lambda r: (None, None, None, r)  # noqa: E731
    assert partial_grid_reason({}) is None  # nothing evaluated
    assert partial_grid_reason(None) == "GRID_EVALS_MISSING"  # R20-LPON-FIX2: absent grid cannot be judged (fail-open)
    assert partial_grid_reason({(1, 1): ok, (2, 1): ok}) is None
    for reason in ("LEG1_STATE_RANGE_INCOMPLETE", "LEG2_ITERATION_CAP_EXCEEDED", "LEG1_V4_DYNAMIC_FEE_UNRESOLVED",
                   "LEG1_NO_LOCAL_TICK_WINDOW", "LEG2_MISSING_V3V4_STATE", "LEG1_SOMETHING_NEW"):
        assert partial_grid_reason({(1, 1): ok, (1, 2): fail(reason)}) is not None, reason
    # a REAL infeasibility is not a hole; a pruned direction was never evaluated
    assert partial_grid_reason({(1, 1): ok, (1, 2): fail("LEG1_NO_PROGRESS_INSUFFICIENT_LIQUIDITY")}) is None
    assert partial_grid_reason({(1, 1): ok, (2, 1): fail("DIRECTION_PRUNED_BY_MID")}) is None
    # a direction whose EVERY point failed locally is also a hole
    assert partial_grid_reason({(1, 1): ok, (2, 1): fail("LEG1_STATE_RANGE_INCOMPLETE"),
                                (2, 2): fail("LEG1_STATE_RANGE_INCOMPLETE")}) is not None


def test_decide_partial_grid_is_untrusted_pass_even_when_the_net_looks_terrible():
    grid = _ok_grid()
    grid[(1, 300 * 10**6)] = (None, None, None, "LEG1_STATE_RANGE_INCOMPLETE")
    res = _res(dir1_net_usd=-9.0, grid_evals=grid)
    dec, hold, net, _m, why = _decide(res)
    assert (dec, hold, net, why) == ("untrusted_pass", False, None, "UNTRUSTED:PARTIAL_GRID")
    # the same result with only real failures is judged on its net (drop)
    grid2 = _ok_grid()
    grid2[(1, 300 * 10**6)] = (None, None, None, "LEG1_NO_PROGRESS_INSUFFICIENT_LIQUIDITY")
    assert _decide(_res(dir1_net_usd=-9.0, grid_evals=grid2))[0] == "drop"
    # dict results (audit rows / mocks) take the same path
    d = _res(dir1_net_usd=-9.0, grid_evals=grid).to_dict()
    assert _decide(d)[4] == "UNTRUSTED:PARTIAL_GRID"


# ===========================================================================
# MINOR: non-finite net / no direction net (M21) / window age
# ===========================================================================
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_net_is_untrusted_pass(bad):
    for res in (_res(dir1_net_usd=bad), _res(dir1_net_usd=-9.0, dir2_net_usd=bad, dir2_size_usd=25.0)):
        dec, hold, net, _m, why = _decide(res)
        assert (dec, hold, net, why) == ("untrusted_pass", False, None, "UNTRUSTED:NONFINITE_NET")


def test_ok_result_without_any_direction_net_is_untrusted_pass():  # kills M21
    res = LocalPrescreenResult(ok=True, reason="OK")  # no dir net at all
    assert _decide(res)[0::4] == ("untrusted_pass", "UNTRUSTED:NO_DIRECTION_NET")


def test_window_age_limit_is_opt_in_and_per_window():
    old = _res(dir1_net_usd=-5.0, window_age_s_cheap=10.0, window_age_s_expensive=400.0)
    assert _decide(old)[0] == "drop"  # limit 0 = off
    assert _decide(old, max_window_age_s=0.0)[0] == "drop"
    dec, _h, _n, _m, why = _decide(old, max_window_age_s=300.0)
    assert dec == "untrusted_pass" and why == "UNTRUSTED:WINDOW_STALE"
    assert _decide(old, max_window_age_s=400.0)[0] == "drop"  # equal is not stale
    young = _res(dir1_net_usd=-5.0, window_age_s_cheap=10.0, window_age_s_expensive=None)  # V2 leg has no window
    assert _decide(young, max_window_age_s=60.0)[0] == "drop"


# ===========================================================================
# M6 / M6b hooked default, CLI validation
# ===========================================================================
def test_hooked_v4_default_is_pass_in_config_and_cli():  # kills M6 / M6b
    assert PipelineConfig().prescreen_hooked_v4 == "pass"
    assert build_parser().parse_args(ARGS).prescreen_hooked_v4 == "pass"


def _parse(*extra: str):
    p = build_parser()
    args = p.parse_args(ARGS + list(extra))
    validate_prescreen_args(p, args)
    return args


def test_cli_rejects_on_with_non_rpc_quote_mode():
    assert _parse("--local-prescreen", "on").quote_mode == "rpc"
    for qm in ("local", "local+verify"):
        with pytest.raises(SystemExit) as e:
            _parse("--local-prescreen", "on", "--quote-mode", qm)
        assert e.value.code == 2
    _parse("--local-prescreen", "audit", "--quote-mode", "local")  # audit/off keep their old combinations
    _parse("--local-prescreen", "off", "--quote-mode", "local")


@pytest.mark.parametrize("flag,value", [
    ("--prescreen-holdout-pct", "-0.1"), ("--prescreen-holdout-pct", "100.5"),
    ("--prescreen-drop-sample-pct", "-1"), ("--prescreen-drop-sample-pct", "101"),
    ("--prescreen-m-abs-usd", "-0.01"), ("--prescreen-m-bps", "-1"),
    ("--prescreen-max-window-age-s", "-5"), ("--prescreen-holdout-pct", "nan"),
])
def test_cli_rejects_out_of_range_prescreen_numbers(flag, value):
    with pytest.raises(SystemExit) as e:
        _parse(flag, value)
    assert e.value.code == 2


def test_main_validates_before_doing_anything_else(monkeypatch):
    import tools.shadow.runner as runner
    monkeypatch.setattr("sys.argv", ["runner", *ARGS, "--local-prescreen", "on", "--quote-mode", "local"])
    with pytest.raises(SystemExit) as e:
        runner.main()
    assert e.value.code == 2
    monkeypatch.setattr("sys.argv", ["runner", *ARGS, "--prescreen-holdout-pct", "150"])
    with pytest.raises(SystemExit) as e:
        runner.main()
    assert e.value.code == 2


def test_cli_accepts_the_boundaries_and_new_flag_default():
    a = _parse("--prescreen-holdout-pct", "0", "--prescreen-drop-sample-pct", "100", "--prescreen-m-abs-usd", "0",
               "--prescreen-m-bps", "0")
    assert a.prescreen_max_window_age_s == 0.0
    assert _parse("--prescreen-max-window-age-s", "120").prescreen_max_window_age_s == 120.0
    actions = {a.option_strings[0]: a for a in build_parser()._actions if a.option_strings}
    for flag in ("--local-audit-max-per-sec", "--local-audit-max-cpu-ms-per-sec"):
        assert "(audit/on)" in actions[flag].help and "audit only" not in actions[flag].help, flag


# ===========================================================================
# pipeline level (on mode)
# ===========================================================================
class _Quotes:
    def __init__(self) -> None:
        self.calls: List[int] = []

    def __call__(self, **kw: Any) -> QuoteResult:
        self.calls.append(kw["signal"].block_number)
        return _fake_quote()


def _on_pipeline(tmp_path: Path, **cfg: Any) -> pm.SignalPipeline:
    kw: Dict[str, Any] = dict(
        min_net_profit_usd=0.10, prescreen_holdout_pct=0.0, prescreen_drop_sample_pct=100.0,
        local_audit_path=tmp_path / "local_audit.jsonl", signals_jsonl_path=tmp_path / "signals.jsonl",
        prescreen_seed=1,
    )
    kw.update(cfg)
    return _make_pipeline(tmp_path, prescreen="on", **kw)


def _fire(p: pm.SignalPipeline, block: int, reserve1_b: int = 21_000_000) -> list:
    p.handle_log(_sync_log(POOL_A, block, 10_000 * 10**18, 20_000_000 * 10**6, "0xa"), 1)
    return p.handle_log(_sync_log(POOL_B, block, 10_000 * 10**18, reserve1_b * 10**6, "0xb"), 2)


def _fire_b(p: pm.SignalPipeline, block: int, reserve1_b: int = 21_000_000, log_index: int = 0, tx: str = "0xb") -> list:
    """Only pool B moves (pool A keeps its state): exactly ONE signal per call."""
    log = _sync_log(POOL_B, block, 10_000 * 10**18, reserve1_b * 10**6, tx)
    log["logIndex"] = hex(log_index)
    return p.handle_log(log, 3)


def _signals(tmp_path: Path) -> List[Dict[str, Any]]:
    f = tmp_path / "signals.jsonl"
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()] if f.exists() else []


NEG = {"ok": True, "reason": "OK", "dir1_net_usd": -0.50, "dir1_size_usd": 100.0, "partial_grid_reason": None}
POS = {"ok": True, "reason": "OK", "dir1_net_usd": 0.50, "dir1_size_usd": 100.0, "partial_grid_reason": None}


@pytest.mark.parametrize("path", ["sync", "async_priority", "async_fifo"])
def test_dropped_signal_never_reaches_quote_signal(tmp_path, monkeypatch, path):  # kills M5
    q = _Quotes()
    monkeypatch.setattr(pm, "quote_signal", q)
    cfg: Dict[str, Any] = {}
    if path != "sync":
        cfg = dict(async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=16, max_quote_lag_blocks=1000,
                   quote_scheduler="priority" if path == "async_priority" else "fifo")
    p = _on_pipeline(tmp_path, **cfg)
    p._prescreen_estimate = lambda *a, **k: dict(NEG)
    assert _fire(p, 100) == []
    if path != "sync":
        p.pump_quote_results()
        p.shutdown_quote_workers()
        p.pump_quote_results()
    assert q.calls == []  # 0 eth_call for a dropped signal
    assert p.stats.signals_dropped_local_prescreen == 1 and p.prescreen_stats.prescreen_dropped == 1
    assert p.stats.quotes_attempted == 0
    p.writer.close()
    p.close()


def test_dropped_signal_is_logged_with_status_dropped_local_prescreen(tmp_path, monkeypatch):  # kills M22
    monkeypatch.setattr(pm, "quote_signal", _Quotes())
    p = _on_pipeline(tmp_path)
    p._prescreen_estimate = lambda *a, **k: dict(NEG)
    _fire(p, 100)
    p.writer.close()
    p.close()
    sigs = _signals(tmp_path)
    assert [s["status"] for s in sigs] == ["DROPPED_LOCAL_PRESCREEN"]
    assert str(sigs[0]["reason"]).startswith("LOCAL_NET_BELOW_THRESHOLD")


@pytest.mark.parametrize("pct,expect_rows", [(0.0, 0), (100.0, 3)])
def test_drop_sampling_extremes_write_none_or_all(tmp_path, monkeypatch, pct, expect_rows):  # kills M15
    monkeypatch.setattr(pm, "quote_signal", _Quotes())
    p = _on_pipeline(tmp_path, prescreen_drop_sample_pct=pct)
    p._prescreen_estimate = lambda *a, **k: dict(NEG)
    _fire(p, 100)
    for blk in (101, 102):
        _fire_b(p, blk)
    assert p.stats.signals_dropped_local_prescreen == 3
    _close(p)
    rows = _rows(tmp_path / "local_audit.jsonl") if (tmp_path / "local_audit.jsonl").exists() else []
    assert len(rows) == expect_rows and all(r["decision"] == "drop" for r in rows)
    assert p.prescreen_stats.prescreen_drop_samples == expect_rows


def test_drop_sampling_fraction_follows_the_pct(tmp_path, monkeypatch):  # kills "always write" for 0 < pct < 100
    monkeypatch.setattr(pm, "quote_signal", _Quotes())
    p = _on_pipeline(tmp_path, prescreen_drop_sample_pct=30.0, prescreen_seed=7)
    p._prescreen_estimate = lambda *a, **k: dict(NEG)
    _fire(p, 100)
    for blk in range(101, 111):
        _fire_b(p, blk)
    n = p.stats.signals_dropped_local_prescreen
    assert n == 11
    rng = random.Random(7)
    expect = sum(1 for _ in range(n) if rng.random() * 100.0 < 30.0)
    assert 0 < expect < n  # the seed was picked so that the check is not vacuous
    assert p.prescreen_stats.prescreen_drop_samples == expect
    _close(p)
    assert len(_rows(tmp_path / "local_audit.jsonl")) == expect


def test_pipeline_applies_the_window_age_limit(tmp_path, monkeypatch):
    q = _Quotes()
    monkeypatch.setattr(pm, "quote_signal", q)
    stale = dict(NEG, window_age_s_cheap=500.0, window_age_s_expensive=None)
    p = _on_pipeline(tmp_path, prescreen_max_window_age_s=60.0)
    p._prescreen_estimate = lambda *a, **k: dict(stale)
    assert len(_fire(p, 100)) == 1 and q.calls == [100]  # would be a drop without the age limit
    ps = p.prescreen_stats
    assert ps.untrusted_pass_window_stale == 1 and ps.prescreen_dropped == 0
    _close(p)
    sub = tmp_path / "nolimit"
    sub.mkdir()
    p2 = _on_pipeline(sub)  # default 0 = no limit -> the same estimate is dropped
    p2._prescreen_estimate = lambda *a, **k: dict(stale)
    assert _fire(p2, 100) == [] and p2.prescreen_stats.prescreen_dropped == 1
    p2.writer.close()
    p2.close()


def test_estimate_returning_none_is_untrusted_pass_and_still_quoted(tmp_path, monkeypatch):  # kills M7
    q = _Quotes()
    monkeypatch.setattr(pm, "quote_signal", q)
    p = _on_pipeline(tmp_path)
    p._prescreen_estimate = lambda *a, **k: None  # CPU budget / rate limit skip
    orders = _fire(p, 100)
    assert len(orders) == 1 and q.calls == [100] and orders[0].local_prescreen_decision == "untrusted_pass"
    ps = p.prescreen_stats
    assert (ps.untrusted_pass_budget, ps.prescreen_pass_untrusted, ps.prescreen_dropped) == (1, 1, 0)
    _close(p)


# ===========================================================================
# BLOCKER-1 exceptions
# ===========================================================================
def _boom(*a: Any, **k: Any):
    raise RuntimeError("boom")


def test_on_mode_estimate_exception_passes_counts_and_writes_the_row(tmp_path, monkeypatch):
    q = _Quotes()
    monkeypatch.setattr(pm, "quote_signal", q)
    monkeypatch.setattr(lq, "local_prescreen_estimate", _boom)
    p = _on_pipeline(tmp_path)
    orders = _fire(p, 100)  # must not raise out of handle_log
    assert len(orders) == 1 and q.calls == [100]
    assert orders[0].local_prescreen_decision == "untrusted_pass"
    ps = p.prescreen_stats
    assert ps.prescreen_estimate_errors == 1 and ps.prescreen_pass_untrusted == 1
    assert ps.untrusted_pass_estimate_exception == 1 and ps.prescreen_dropped == 0
    _close(p)
    (row,) = _rows(tmp_path / "local_audit.jsonl")
    assert row["decision"] == "untrusted_pass" and row["local_reason"] == "ESTIMATE_EXCEPTION"
    assert row["decision_reason"] == "UNTRUSTED:ESTIMATE_EXCEPTION" and row["onchain_ok"] is True


def test_on_mode_decide_exception_passes_too(tmp_path, monkeypatch):
    q = _Quotes()
    monkeypatch.setattr(pm, "quote_signal", q)
    monkeypatch.setattr(lq, "prescreen_decide", _boom)
    p = _on_pipeline(tmp_path)
    p._prescreen_estimate = lambda *a, **k: dict(NEG)  # would be a drop if decide worked
    orders = _fire(p, 100)
    assert len(orders) == 1 and q.calls == [100]
    ps = p.prescreen_stats
    assert (ps.prescreen_estimate_errors, ps.prescreen_pass_untrusted, ps.prescreen_dropped) == (1, 1, 0)
    _close(p)
    (row,) = _rows(tmp_path / "local_audit.jsonl")
    assert row["decision_reason"] == "UNTRUSTED:ESTIMATE_EXCEPTION"


def test_audit_mode_estimate_exception_records_one_row_and_carries_on(tmp_path, monkeypatch):
    q = _Quotes()
    monkeypatch.setattr(pm, "quote_signal", q)
    monkeypatch.setattr(lq, "local_prescreen_estimate", _boom)
    p = _make_pipeline(tmp_path)  # audit
    orders = _fire(p, 100)
    assert len(orders) == 1 and q.calls == [100]  # the RPC path is untouched
    assert p.prescreen_stats.prescreen_estimate_errors == 1
    _close(p)
    (row,) = _rows(tmp_path / "local_audit.jsonl")
    assert row["local_ok"] is False and row["local_reason"] == "ESTIMATE_EXCEPTION" and row["onchain_ok"] is True
    assert "decision" not in row  # audit rows keep their shape


def test_audit_row_writer_exception_never_reaches_the_caller(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "quote_signal", _Quotes())
    p = _make_pipeline(tmp_path)
    monkeypatch.setattr(p, "_write_local_audit_row_impl", _boom)
    assert len(_fire(p, 100)) == 1
    assert p.prescreen_stats.prescreen_estimate_errors == 1
    _close(p)


# ===========================================================================
# MAJOR-1 end to end: the REAL local_prescreen_estimate, only local_quote_two_leg is faked
# ===========================================================================
def _fake_two_leg(fail_above_usd=None, gross_bps=0.01, real_infeasible=False):
    def fake(**kw: Any):
        amt = kw["amount_in"]
        if fail_above_usd is not None and amt / 1e6 > fail_above_usd:
            reason = "LEG1_NO_PROGRESS_INSUFFICIENT_LIQUIDITY" if real_infeasible else "LEG1_STATE_RANGE_INCOMPLETE"
            return QuoteResult(ok=False, reason=reason), 0.0
        gross = int(amt * gross_bps / 1e4)
        return QuoteResult(
            ok=True, reason="OK", size_quote_units=amt, direction=kw["direction"], leg1_out=1, leg2_out=amt + gross,
            gross_profit_quote_units=gross, tok_quote=USDG_ADDR, tok_quote_decimals=6, tok_base=WETH_ADDR), 0.0
    return fake


def test_end_to_end_partial_grid_failure_is_passed_not_dropped(tmp_path, monkeypatch):
    """Nothing but local_quote_two_leg is mocked. The $25/$100 points succeed (1 bp gross -> net far below the
    threshold, which on its own is a DROP) while $300+ fail with a local-only reason: the whole signal passes."""
    q = _Quotes()
    monkeypatch.setattr(pm, "quote_signal", q)
    monkeypatch.setattr(lq, "local_quote_two_leg", _fake_two_leg(fail_above_usd=AMOUNT_GRID_USDG[1]))
    p = _on_pipeline(tmp_path)
    orders = _fire(p, 100)
    assert len(orders) == 1 and q.calls == [100]
    assert orders[0].local_prescreen_decision == "untrusted_pass"
    ps = p.prescreen_stats
    assert ps.untrusted_pass_partial_grid == 1 and ps.prescreen_pass_untrusted == 1 and ps.prescreen_dropped == 0
    _close(p)
    (row,) = _rows(tmp_path / "local_audit.jsonl")
    assert row["local_ok"] is True and row["decision"] == "untrusted_pass"
    assert row["decision_reason"] == "UNTRUSTED:PARTIAL_GRID"
    assert row["local_best_net_usd"] is not None and row["local_best_net_usd"] < 0.10  # would have been dropped


def test_end_to_end_control_real_infeasible_failures_still_drop(tmp_path, monkeypatch):
    """Control for the test above: the SAME grid shape, but the $300+ points fail for a REAL infeasibility (the pool
    cannot absorb the size) -- that is not a hole, so the signal is judged on its (tiny) net and dropped."""
    q = _Quotes()
    monkeypatch.setattr(pm, "quote_signal", q)
    monkeypatch.setattr(lq, "local_quote_two_leg", _fake_two_leg(fail_above_usd=AMOUNT_GRID_USDG[1], real_infeasible=True))
    p = _on_pipeline(tmp_path)
    assert _fire(p, 100) == [] and q.calls == []
    assert p.prescreen_stats.prescreen_dropped == 1 and p.prescreen_stats.untrusted_pass_partial_grid == 0
    p.writer.close()
    p.close()


# ===========================================================================
# pass counters after a REAL enqueue
# ===========================================================================
def test_pass_counters_follow_the_real_enqueue_and_dropped_ones_are_counted_apart(tmp_path, monkeypatch):
    gate = threading.Event()
    started = threading.Event()

    def blocking_quote(**kw: Any) -> QuoteResult:
        started.set()
        gate.wait(10)
        return _fake_quote()

    monkeypatch.setattr(pm, "quote_signal", blocking_quote)
    p = _on_pipeline(tmp_path, async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=1,
                     max_quote_lag_blocks=10_000, quote_scheduler="priority")
    p._prescreen_estimate = lambda *a, **k: dict(POS)
    ps = p.prescreen_stats
    _fire(p, 100, 21_000_000)  # signal #1 -> taken by the (blocked) worker
    assert started.wait(5)
    assert ps.prescreen_pass_positive == 1 and ps.prescreen_pass_then_dropped == 0
    _fire_b(p, 101, 21_000_000)  # #2 -> waits in the queue (maxsize 1)
    assert ps.prescreen_pass_positive == 2
    _fire_b(p, 102, 20_300_000)  # #3 -> smaller excess: rejected (queue_full) -> never counted as a pass
    assert (ps.prescreen_pass_positive, ps.prescreen_pass_then_dropped) == (2, 1)
    _fire_b(p, 103, 23_000_000)  # #4 -> bigger excess: evicts #2 -> #2 moves out of the pass counter
    assert (ps.prescreen_pass_positive, ps.prescreen_pass_then_dropped) == (2, 2)
    assert p.stats.signals_dropped_queue_full == 2
    gate.set()
    assert _wait(lambda: (p.pump_quote_results(), p.stats.quotes_ok >= 2)[1])
    _close(p)
    # every pass-decided signal is accounted exactly once: queued-and-quoted or counted as dropped after pass
    assert ps.prescreen_pass_positive + ps.prescreen_pass_then_dropped == 4


def test_coalesced_duplicate_is_counted_as_pass_then_dropped(tmp_path, monkeypatch):
    gate = threading.Event()
    started = threading.Event()

    def blocking_quote(**kw: Any) -> QuoteResult:
        started.set()
        gate.wait(10)
        return _fake_quote()

    monkeypatch.setattr(pm, "quote_signal", blocking_quote)
    p = _on_pipeline(tmp_path, async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=8,
                     max_quote_lag_blocks=10_000, quote_scheduler="priority")
    p._prescreen_estimate = lambda *a, **k: dict(POS)
    ps = p.prescreen_stats
    _fire(p, 100)
    assert started.wait(5)
    assert ps.prescreen_pass_positive == 1
    # three signals with the SAME (cheap, expensive, block) key while the worker is busy -> they coalesce
    _fire_b(p, 101, 22_000_000, log_index=1)  # queued
    assert (ps.prescreen_pass_positive, ps.prescreen_pass_then_dropped) == (2, 0)
    _fire_b(p, 101, 21_000_000, log_index=2)  # lower excess: the newcomer loses, never counted as a pass
    assert (ps.prescreen_pass_positive, ps.prescreen_pass_then_dropped) == (2, 1)
    _fire_b(p, 101, 23_000_000, log_index=3)  # higher excess: replaces the queued one, which leaves the pass counter
    assert (ps.prescreen_pass_positive, ps.prescreen_pass_then_dropped) == (2, 2)
    assert p.stats.signals_coalesced == 2
    gate.set()
    assert _wait(lambda: (p.pump_quote_results(), p.stats.quotes_ok >= 2)[1])
    _close(p)
    assert (ps.prescreen_pass_positive, ps.prescreen_pass_then_dropped) == (2, 2)


def test_sync_path_counts_each_pass_once(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "quote_signal", _Quotes())
    p = _on_pipeline(tmp_path)
    p._prescreen_estimate = lambda *a, **k: dict(POS)
    _fire(p, 100)
    assert (p.prescreen_stats.prescreen_pass_positive, p.prescreen_stats.prescreen_pass_then_dropped) == (1, 0)
    _close(p)


# ===========================================================================
# MAJOR-3: false-drop basis in analyze_local_audit
# ===========================================================================
def _hrow(net: float, local_reason: str = "OK", decision_reason: Any = "HOLDOUT:LOCAL_NET_BELOW_THRESHOLD:net=0", **kw):
    r = {"pool_type": "v2/v2", "is_hooked": False, "local_ok": local_reason == "OK", "local_reason": local_reason,
         "decision": "holdout", "holdout": True, "onchain_ok": True, "onchain_net_usd": net, "size_usd": 100.0,
         "pool_cheap": "0xc", "pool_expensive": "0xe", "onchain_block": 1}
    if decision_reason is not None:
        r["decision_reason"] = decision_reason
    r.update(kw)
    return r


def _write(path: Path, rows) -> Path:
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return path


def test_false_drop_primary_basis_is_local_net_holdouts_only(tmp_path):
    rows = [
        _hrow(0.50), _hrow(-0.20), _hrow(-0.20), _hrow(0.03),  # local_net bucket: 4 rows, 1 false drop (>= $0.10)
        _hrow(0.90, local_reason="UNSUPPORTED_V2_FACTORY:cheap:0xc802:FEE0", decision_reason="HOLDOUT:DROP_CANDIDATE:x"),
        _hrow(0.90, decision_reason="HOLDOUT:HOOKED_V4_POLICY_DROP"),  # local_reason OK but a hooked-policy drop
    ]
    rows += [{"pool_type": "v2/v2", "is_hooked": False, "local_ok": True, "local_reason": "OK", "decision": "pass",
              "onchain_ok": True, "onchain_net_usd": 1.0}]
    om = parse_audit_file(_write(tmp_path / "h.jsonl", rows), min_net_profit_usd=0.02)["strata"]["ALL"]["on_mode"]
    # primary
    assert om["holdout_samples_n"] == 4 and om["holdout_false_drop_k"] == 1
    assert om["holdout_false_drop_rate"] == pytest.approx(0.25) and "local_net_bucket" in om["holdout_primary_basis"]
    # (a) all holdouts, same >= $0.10 criterion
    assert om["holdout_all_samples_n"] == 6 and om["holdout_all_false_drop_k"] == 3
    assert om["holdout_all_false_drop_rate"] == pytest.approx(0.5)
    # (b) leak basis: local_net holdouts with onchain net >= min_net_profit_usd (0.02): 0.50 and 0.03
    assert om["holdout_leak_threshold_usd"] == 0.02 and om["holdout_leak_k"] == 2
    assert om["holdout_leak_net_usd_sum"] == pytest.approx(0.53)
    assert om["holdout_leak_wilson_95_lower"] is not None
    md = render_markdown_report(parse_audit_file(_write(tmp_path / "h2.jsonl", rows)))
    assert "主判据" in md and "local_net 桶" in md and "(a) 全部 holdout" in md and "(b) 漏利" in md


def test_rows_without_decision_reason_use_local_reason_only(tmp_path):
    rows = [_hrow(0.5, decision_reason=None), _hrow(-1.0, decision_reason=None),
            _hrow(0.5, local_reason="V4_HOOKS_NONZERO:cheap", decision_reason=None)]
    om = parse_audit_file(_write(tmp_path / "l.jsonl", rows))["strata"]["ALL"]["on_mode"]
    assert om["holdout_samples_n"] == 2 and om["holdout_false_drop_k"] == 1 and om["holdout_all_samples_n"] == 3


def test_window_age_strata_buckets_and_basis(tmp_path):
    def r(age_c, age_e, d, **kw):
        row = {"pool_type": "v3/v3", "local_ok": True, "onchain_ok": True, "delta_gross_bps": d,
               "window_age_s_cheap": age_c, "window_age_s_expensive": age_e,
               "later_same_block_swap_cheap": False, "later_same_block_swap_expensive": False}
        row.update(kw)
        return row

    rows = [r(10, 20, 0.1), r(59.9, None, 0.2), r(60, 5, 1.0), r(299, 10, 2.0), r(300, 1, 3.0), r(10, 900, 40.0),
            r(None, None, 0.0), r(10, 20, 500.0, later_same_block_swap_cheap=True),  # dirty: excluded
            r(10, 20, 9.0, local_ok=False)]  # local not ok: excluded
    wa = compute_window_age_strata(rows)
    b = wa["buckets"]
    assert wa["basis"] == "clean"
    assert b["<60s"]["rows"] == 2 and b["<60s"]["delta_bps_max"] == pytest.approx(0.2)
    assert b["60-300s"]["rows"] == 2 and b["60-300s"]["delta_bps_max"] == pytest.approx(2.0)  # age = the OLDER window
    assert b[">300s"]["rows"] == 2 and b[">300s"]["delta_bps_max"] == pytest.approx(40.0)  # 300 is inclusive here
    assert b["no_window"]["rows"] == 1
    legacy = [{k: v for k, v in x.items() if not k.startswith("later_")} for x in rows]
    assert compute_window_age_strata(legacy)["basis"] == "all"
    rep = parse_audit_file(_write(tmp_path / "w.jsonl", rows))
    assert rep["window_age_strata"]["buckets"]["60-300s"]["rows"] == 2
    assert "窗口年龄分层" in render_markdown_report(rep)


# ===========================================================================
# off+audit one population; on is separate; double mix split; sensitivity run_summary fallback
# ===========================================================================
def test_off_and_audit_orders_are_one_population_but_on_is_not():
    from tools.shadow.sensitivity import prescreen_info, prescreen_population
    assert prescreen_population("off") == prescreen_population("audit") != prescreen_population("on")
    rd = lambda modes: {"orders": [({"local_prescreen": m} if m else {}) for m in modes], "joined": []}  # noqa: E731
    merged = prescreen_info(rd(["audit", "off", None]), None)
    assert merged["mixed"] is False and merged["mode"] == "off+audit"
    assert merged["order_counts"] == {"audit": 1, "off": 2} and merged["population_counts"] == {"off+audit": 3}
    assert prescreen_info(rd(["audit", "audit"]), "audit")["mode"] == "audit"
    mixed = prescreen_info({"orders": [{"local_prescreen_decision": "pass"}, {"local_prescreen": "audit"}], "joined": []}, None)
    assert mixed["mixed"] is True and set(mixed["population_counts"]) == {"on", "off+audit"}


def test_gate_check_merges_off_and_audit_sessions_but_not_on(tmp_path):
    from tools.shadow.gate_check import _prescreen_gate_block_reason, build_gate_report
    s = lambda m: {"complete": True, "local_prescreen_mode": m, "session_dir": f"s_{m}"}  # noqa: E731
    assert _prescreen_gate_block_reason([s("off"), s("audit")]) is None  # R20-LPON-FIX: same signal population
    assert _prescreen_gate_block_reason([s("off"), s("audit"), s("off")]) is None
    assert _prescreen_gate_block_reason([s("on"), s("off")]) is not None
    assert _prescreen_gate_block_reason([s("on"), s("audit")]) is not None
    assert _prescreen_gate_block_reason([s("on"), s("on")]) is None
    # real directories: one off + one audit session is NOT blocked, on + audit is
    d_off, d_audit, d_on = tmp_path / "off", tmp_path / "audit", tmp_path / "on"
    _lpon_session(d_off, [None, None])
    _lpon_session(d_audit, [None, None], run_summary_prescreen="audit")
    _lpon_session(d_on, ["pass", "pass"])
    ok = build_gate_report([d_off, d_audit])
    assert ok["local_prescreen_gate_block"] is None and ok["local_prescreen_modes"] == ["audit", "off"]
    bad = build_gate_report([d_on, d_audit])
    assert bad["local_prescreen_gate_block"] and bad["gates"]["1"]["verdict"] == "UNKNOWN"


def test_daily_report_does_not_split_off_plus_audit_orders(tmp_path):
    from tools.shadow.daily_report import build_report
    d = tmp_path / "mix"
    _lpon_session(d, [None, None, None], run_summary_prescreen="audit")
    rep = build_report(d)
    assert rep.get("mixed_local_prescreen") is not True
    assert rep["local_prescreen"]["mode"] == "audit"  # run_summary fallback, not "off"


def test_sensitivity_report_shows_audit_from_run_summary(tmp_path):
    from tools.shadow.sensitivity import render_markdown_for_report, run_sensitivity
    d = tmp_path / "aud"
    _lpon_session(d, [None, None], run_summary_prescreen="audit")
    report, run_data = run_sensitivity(d, (30.0,))
    assert report["local_prescreen"]["mode"] == "audit"
    md = render_markdown_for_report(d, run_data, report)
    assert "local_prescreen (orders in this report): {'audit': 2}" in md  # the :689 fallback, not {'off': 2}


def test_sensitivity_splits_by_scheduler_and_prescreen_combination(tmp_path):
    from tools.shadow.sensitivity import render_markdown_for_report, run_sensitivity
    d = tmp_path / "dbl"
    _lpon_session(d, ["pass", "pass", None, None], run_summary_prescreen=None)
    f = d / "shadow_orders.jsonl"
    rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
    for i, o in enumerate(rows):
        o["quote_scheduler"] = "priority" if i % 2 == 0 else "fifo"
    f.write_text("\n".join(json.dumps(o) for o in rows) + "\n", encoding="utf-8")
    report, run_data = run_sensitivity(d, (30.0,))
    assert report["quote_scheduler"]["mixed"] and report["local_prescreen"]["mixed"]
    combos = set(report["by_scheduler_and_local_prescreen"])
    assert combos == {"priority|on", "fifo|on", "priority|off+audit", "fifo|off+audit"}
    assert report["submit_latency_ms_results"] == {} and report["gate2_strict"]["verdict"] == "UNKNOWN"
    md = render_markdown_for_report(d, run_data, report)
    assert "quote_scheduler = priority / local_prescreen = on" in md and "local_prescreen = off+audit" in md


# ===========================================================================
# R20-LPON-FIX2: analyze replays audit rows through the SAME prescreen_decide as the on pipeline
# ===========================================================================
from tools.shadow.analyze_local_audit import (  # noqa: E402
    local_decision,
    replay_on_decision,
    row_to_prescreen_result,
)

M_ABS, M_BPS, THR = 0.02, 5.0, 0.10


def _estimate(grid=None, **kw: Any) -> Dict[str, Any]:
    """A LocalPrescreenResult as the real estimator would hand it over (partial_grid_reason derived from the grid)."""
    grid = grid if grid is not None else _ok_grid()
    base = dict(ok=True, reason="OK", grid_evals=grid, partial_grid_reason=partial_grid_reason(grid),
                dir1_net_usd=-1.0, dir1_size_usd=100.0, best_size_usd=100.0, latency_ms=0.1)
    base.update(kw)
    return LocalPrescreenResult(**base).to_dict()


def _hole_grid():
    g = _ok_grid()
    g[(1, 300 * 10**6)] = (None, None, None, "LEG1_STATE_RANGE_INCOMPLETE")
    return g


# (id, estimate-dict, hooked?, policy, max_age, expected decision)
CONSISTENCY_CASES = [
    ("pass-positive", _estimate(dir1_net_usd=0.50), False, "pass", 0.0, "pass"),
    ("drop-negative", _estimate(dir1_net_usd=-0.50), False, "pass", 0.0, "drop"),
    ("pass-by-own-margin-dir2", _estimate(dir1_net_usd=0.07, dir1_size_usd=25.0, dir2_net_usd=0.05, dir2_size_usd=1000.0),
     False, "pass", 0.0, "pass"),
    ("drop-both-dirs-miss", _estimate(dir1_net_usd=0.07, dir1_size_usd=25.0, dir2_net_usd=-0.45, dir2_size_usd=1000.0),
     False, "pass", 0.0, "drop"),
    ("untrusted-not-ok", {"ok": False, "reason": "UNVERIFIED_V2_FEE:cheap:x", "latency_ms": 0.1}, False, "pass", 0.0,
     "untrusted_pass"),
    ("untrusted-no-direction-net", _estimate(dir1_net_usd=None, dir1_size_usd=None), False, "pass", 0.0, "untrusted_pass"),
    ("untrusted-partial-grid", _estimate(grid=_hole_grid(), dir1_net_usd=-9.0), False, "pass", 0.0, "untrusted_pass"),
    ("untrusted-nonfinite", _estimate(dir1_net_usd=float("nan")), False, "pass", 0.0, "untrusted_pass"),
    ("untrusted-window-stale", _estimate(dir1_net_usd=-9.0, window_age_s_cheap=500.0), False, "pass", 60.0, "untrusted_pass"),
    ("fresh-window-judged-on-net", _estimate(dir1_net_usd=-9.0, window_age_s_cheap=5.0), False, "pass", 60.0, "drop"),
    ("drop-unsupported-v2", {"ok": False, "reason": "UNSUPPORTED_V2_FACTORY:cheap:0xc802:FEE0", "latency_ms": 0.1},
     False, "pass", 0.0, "drop"),
    ("drop-unsupported-v3-variant", {"ok": False, "reason": "UNSUPPORTED_V3_VARIANT:cheap:0xf0", "latency_ms": 0.1},
     False, "pass", 0.0, "drop"),
    ("hooked-policy-pass", {"ok": False, "reason": "V4_HOOKS_NONZERO:expensive", "latency_ms": 0.1}, True, "pass", 0.0,
     "untrusted_pass"),
    ("hooked-policy-drop", {"ok": False, "reason": "V4_HOOKS_NONZERO:expensive", "latency_ms": 0.1}, True, "drop", 0.0, "drop"),
]


def _hooked_watchlist() -> Dict[str, Dict[str, Any]]:
    from tools.test_local_prescreen_audit import _v2_meta
    hooked = dict(_v2_meta(POOL_B), is_v4=True, hooks="0x" + "12" * 20, tickSpacing=10)  # V2 Sync logs feed the detector; meta says hooked V4
    return {POOL_A: _v2_meta(POOL_A), POOL_B: hooked}


@pytest.mark.parametrize("cid,est,hooked,policy,max_age,expected", CONSISTENCY_CASES, ids=[c[0] for c in CONSISTENCY_CASES])
def test_on_pipeline_and_analyze_decide_the_same_row_identically(tmp_path, monkeypatch, cid, est, hooked, policy, max_age, expected):
    monkeypatch.setattr(pm, "quote_signal", _Quotes())
    cfg: Dict[str, Any] = dict(prescreen_hooked_v4=policy, prescreen_max_window_age_s=max_age,
                               prescreen_m_abs_usd=M_ABS, prescreen_m_bps=M_BPS, min_net_profit_usd=THR)
    if hooked:
        cfg["watchlist"] = _hooked_watchlist()
    p = _on_pipeline(tmp_path, **cfg)
    p._prescreen_estimate = lambda *a, **k: dict(est)
    orders = _fire(p, 100)
    _close(p)
    (row,) = _rows(tmp_path / "local_audit.jsonl")
    pipe_dec = row["decision"]
    assert pipe_dec == expected, f"{cid}: the on pipeline decided {pipe_dec}"
    assert bool(row["is_hooked"]) is hooked
    assert (len(orders) == 1) == (expected != "drop")  # passes were quoted, drops were not
    # analyze replays the audit row with the same parameters
    dec, _why = replay_on_decision(row, M_ABS, M_BPS, THR, hooked_policy=policy, max_window_age_s=max_age)
    assert dec == pipe_dec, f"{cid}: analyze said {dec}, pipeline said {pipe_dec}"
    assert local_decision(row, M_ABS, M_BPS, THR, hooked_policy=policy, max_window_age_s=max_age)[0] == (pipe_dec != "drop")
    rep = parse_audit_file(tmp_path / "local_audit.jsonl", m_abs=M_ABS, m_bps=M_BPS, min_net_profit_usd=THR,
                           hooked_policy=policy, max_window_age_s=max_age)["strata"]["ALL"]
    assert rep["pass_rate_on_rule"] == (0.0 if expected == "drop" else 1.0)
    assert rep["g6_pass_rate_pass"] is (expected == "drop")  # 1 row: pass rate 0% (<= 8%) or 100%


def test_analyze_uses_prescreen_decide_itself_not_a_copy(monkeypatch):
    seen: List[Any] = []
    real = lq.prescreen_decide

    def spy(*a: Any, **k: Any):
        seen.append(k)
        return real(*a, **k)

    monkeypatch.setattr(lq, "prescreen_decide", spy)
    row = {"local_ok": True, "local_reason": "OK", "local_dir1_net_usd": 0.5, "local_dir1_size_usd": 100.0,
           "local_partial_grid_reason": None, "is_hooked": True}
    replay_on_decision(row, 0.03, 7.0, 0.2, hooked_policy="drop", max_window_age_s=90.0)
    (k,) = seen
    assert (k["m_abs_usd"], k["m_bps"], k["min_net_profit_usd"], k["hooked_policy"], k["max_window_age_s"], k["is_hooked"]) \
        == (0.03, 7.0, 0.2, "drop", 90.0, True)


def test_row_to_result_carries_exactly_the_on_decision_inputs():
    row = {"local_ok": True, "local_reason": "OK", "local_dir1_net_usd": 0.1, "local_dir1_size_usd": 25.0,
           "local_dir2_net_usd": None, "local_dir2_size_usd": None, "local_best_size_usd": 25.0,
           "window_age_s_cheap": 3.0, "window_age_s_expensive": None, "local_partial_grid_reason": "x"}
    res = row_to_prescreen_result(row)
    assert res["partial_grid_reason"] == "x" and res["dir1_net_usd"] == 0.1 and res["window_age_s_cheap"] == 3.0
    legacy = row_to_prescreen_result({"local_ok": True, "local_best_net_usd": 0.3, "size_usd": 50.0})
    assert legacy["dir1_net_usd"] == 0.3 and legacy["dir1_size_usd"] == 50.0 and "partial_grid_reason" not in legacy


def test_audit_rows_carry_local_partial_grid_reason_and_it_survives_the_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "quote_signal", _Quotes())
    monkeypatch.setattr(lq, "local_quote_two_leg", _fake_two_leg(fail_above_usd=AMOUNT_GRID_USDG[1]))
    p = _make_pipeline(tmp_path)  # audit mode, real estimator
    _fire(p, 100)
    _close(p)
    (row,) = _rows(tmp_path / "local_audit.jsonl")
    assert "local_partial_grid_reason" in row and "LEG1_STATE_RANGE_INCOMPLETE" in str(row["local_partial_grid_reason"])
    assert replay_on_decision(row, M_ABS, M_BPS, THR)[1] == "UNTRUSTED:PARTIAL_GRID"
    sub = tmp_path / "clean"
    sub.mkdir()
    monkeypatch.setattr(lq, "local_quote_two_leg", _fake_two_leg())
    p2 = _make_pipeline(sub)
    _fire(p2, 100)
    _close(p2)
    (row2,) = _rows(sub / "local_audit.jsonl")
    assert row2["local_partial_grid_reason"] is None


def test_old_rows_without_the_field_are_untrusted_pass_and_reported(tmp_path):
    old = {"pool_type": "v2/v2", "is_hooked": False, "local_ok": True, "local_reason": "OK", "local_best_net_usd": -5.0,
           "size_usd": 100.0, "local_latency_ms": 1.0, "onchain_ok": True, "onchain_net_usd": 0.5}
    new = dict(old, local_partial_grid_reason=None)
    f_old = _write(tmp_path / "old.jsonl", [old] * 4 + [dict(old, local_ok=False, local_reason="UNVERIFIED_V2_FEE:x")])
    f_new = _write(tmp_path / "new.jsonl", [new] * 4)
    so = parse_audit_file(f_old, m_abs=M_ABS, m_bps=M_BPS)["strata"]["ALL"]
    assert so["partial_grid_info_missing_rows"] == 4 and so["decision_counts"] == {"untrusted_partial_grid": 4, "untrusted": 1}
    assert so["pass_rate_on_rule"] == 1.0 and so["pos_recalled_k"] == so["pos_samples_n"] == 5  # conservative: every row passed
    sn = parse_audit_file(f_new, m_abs=M_ABS, m_bps=M_BPS)["strata"]["ALL"]
    assert sn["partial_grid_info_missing_rows"] == 0 and sn["decision_counts"] == {"negative": 4}
    assert sn["pass_rate_on_rule"] == 0.0 and sn["pos_recalled_k"] == 0  # judged on its net: dropped -> missed positives
    md_old = render_markdown_report(parse_audit_file(f_old, m_abs=M_ABS, m_bps=M_BPS))
    assert "部分网格信息缺失" in md_old and "4 个 local_ok 行" in md_old
    assert "部分网格信息缺失" not in render_markdown_report(parse_audit_file(f_new, m_abs=M_ABS, m_bps=M_BPS))


def test_hooked_policy_flag_changes_g6_and_g3_consistently(tmp_path, capsys):
    from tools.shadow import analyze_local_audit as mod
    hooked = {"pool_type": "v4/v3", "is_hooked": True, "local_ok": False, "local_reason": "V4_HOOKS_NONZERO:cheap",
              "onchain_ok": True, "onchain_net_usd": 0.5, "local_latency_ms": 1.0, "local_partial_grid_reason": None}
    ok_neg = {"pool_type": "v2/v2", "is_hooked": False, "local_ok": True, "local_reason": "OK", "local_dir1_net_usd": -1.0,
              "local_dir1_size_usd": 100.0, "onchain_ok": True, "onchain_net_usd": -1.0, "local_latency_ms": 1.0,
              "local_partial_grid_reason": None}
    f = _write(tmp_path / "h.jsonl", [hooked] * 2 + [ok_neg] * 18)
    sp = parse_audit_file(f, m_abs=M_ABS, m_bps=M_BPS, hooked_policy="pass")["strata"]["ALL"]
    sd = parse_audit_file(f, m_abs=M_ABS, m_bps=M_BPS, hooked_policy="drop")["strata"]["ALL"]
    assert sp["pass_rate_on_rule"] == pytest.approx(0.1) and sp["g6_pass_rate_pass"] is False  # hooked rows pass: 10% > 8%
    assert sd["pass_rate_on_rule"] == 0.0 and sd["g6_pass_rate_pass"] is True
    assert sp["pos_recalled_k"] == 2 and sd["pos_recalled_k"] == 0  # G3: hooked positives are recalled only under pass
    out = tmp_path / "r.json"
    import sys as _sys
    _sys.argv = ["analyze", str(f), "--out-json", str(out)]
    assert mod.main() == 0
    assert json.loads(out.read_text(encoding="utf-8"))["hooked_policy"] == "pass"  # default
    _sys.argv = ["analyze", str(f), "--hooked-policy", "drop", "--max-window-age-s", "30", "--out-json", str(out)]
    assert mod.main() == 0
    j = json.loads(out.read_text(encoding="utf-8"))
    assert j["hooked_policy"] == "drop" and j["max_window_age_s"] == 30.0 and j["m_abs"] == 0.02 and j["m_bps"] == 5.0


def test_g2_clean_is_na_when_the_session_was_not_async(tmp_path):
    from tools.shadow import analyze_local_audit as mod
    rows = [{"pool_type": "v3/v3", "is_hooked": False, "local_ok": True, "local_reason": "OK", "onchain_ok": True,
             "local_dir1_net_usd": -1.0, "local_dir1_size_usd": 100.0, "delta_gross_bps": 0.5, "delta_gross_usd": 0.005,
             "later_same_block_swap_cheap": False, "later_same_block_swap_expensive": False,
             "local_partial_grid_reason": None, "local_latency_ms": 1.0} for _ in range(5)]
    f = _write(tmp_path / "a.jsonl", rows)
    assert parse_audit_file(f)["strata"]["ALL"]["g2_delta_gross_pass"] is True  # unknown async: judged as before
    assert parse_audit_file(f, async_quoting=True)["strata"]["ALL"]["g2_delta_gross_pass"] is True
    sync = parse_audit_file(f, async_quoting=False)
    assert sync["strata"]["ALL"]["g2_delta_gross_pass"] is None and sync["g2_clean_basis_valid"] is False
    assert "async_quoting=false" in render_markdown_report(sync)
    # through the CLI, from run_summary.json next to the audit file
    (tmp_path / "run_summary.json").write_text(json.dumps({"local_prescreen": {"config": {"async_quoting": False}}}), encoding="utf-8")
    out = tmp_path / "o.json"
    import sys as _sys
    _sys.argv = ["analyze", str(f), "--out-json", str(out)]
    assert mod.main() == 0
    j = json.loads(out.read_text(encoding="utf-8"))
    assert j["async_quoting"] is False and j["strata"]["ALL"]["g2_delta_gross_pass"] is None
    (tmp_path / "run_summary.json").write_text(json.dumps({"local_prescreen": {"config": {"async_quoting": True}}}), encoding="utf-8")
    assert mod.main() == 0
    assert json.loads(out.read_text(encoding="utf-8"))["strata"]["ALL"]["g2_delta_gross_pass"] is True


def test_pipeline_summary_publishes_async_quoting_for_analyze(tmp_path):
    p = _on_pipeline(tmp_path)
    cfg = p._local_prescreen_summary()["config"]
    assert cfg["async_quoting"] is False and cfg["quote_scheduler"] == "fifo"
    p.writer.close()
    p.close()


def test_runner_help_states_async_only_trust_of_the_clean_basis():
    p = build_parser()
    acts = {a.option_strings[0]: a for a in p._actions if a.option_strings}
    assert "async" in acts["--local-prescreen"].help and "N/A" in acts["--local-prescreen"].help
    assert "synchronous" in acts["--async-quoting"].help


# ---- MINOR 3: absent grid / ZERO_AMOUNT_IN --------------------------------------------------------------------------
def test_absent_grid_information_is_untrusted_and_zero_amount_in_stays_a_hole():
    bare = {"ok": True, "dir1_net_usd": -5.0, "dir1_size_usd": 100.0}  # no grid_evals, no partial_grid_reason
    assert _decide(bare)[0::4] == ("untrusted_pass", "UNTRUSTED:PARTIAL_GRID")
    assert _decide(dict(bare, partial_grid_reason=None))[0] == "drop"  # explicitly "fully judged"
    assert _decide(dict(bare, partial_grid_reason="(1, 2):X"))[4] == "UNTRUSTED:PARTIAL_GRID"
    assert _decide(dict(bare, grid_evals=_hole_grid(), partial_grid_reason=None))[4] == "UNTRUSTED:PARTIAL_GRID"
    zg = _ok_grid()
    zg[(1, 25 * 10**6)] = (None, None, None, "LEG1_ZERO_AMOUNT_IN")  # unchanged: a local-only hole -> pass
    assert partial_grid_reason(zg) is not None
    assert _decide(_res(dir1_net_usd=-5.0, grid_evals=zg))[4] == "UNTRUSTED:PARTIAL_GRID"
    # an object whose grid is empty (nothing evaluated) is not "missing"
    assert _decide(_res(dir1_net_usd=-5.0))[0] == "drop"


# ---- MINOR 1: bookkeeping failures never reach handle_log ------------------------------------------------------------
def test_drop_bookkeeping_exceptions_never_reach_handle_log(tmp_path, monkeypatch):
    q = _Quotes()
    monkeypatch.setattr(pm, "quote_signal", q)
    p = _on_pipeline(tmp_path)
    p._prescreen_estimate = lambda *a, **k: dict(NEG)
    monkeypatch.setattr(p, "_count_prescreen_drop_impl", _boom)
    assert _fire(p, 100) == [] and q.calls == []  # still dropped, nothing raised
    assert p.prescreen_stats.prescreen_estimate_errors == 1
    _close(p)
    sub = tmp_path / "row"
    sub.mkdir()
    p2 = _on_pipeline(sub)
    p2._prescreen_estimate = lambda *a, **k: dict(NEG)
    monkeypatch.setattr(p2, "_write_local_audit_drop_row_impl", _boom)
    assert _fire(p2, 100) == [] and q.calls == []
    assert p2.stats.signals_dropped_local_prescreen == 1 and p2.prescreen_stats.prescreen_dropped == 1  # counted as usual
    assert p2.prescreen_stats.prescreen_estimate_errors == 1 and p2.prescreen_stats.prescreen_drop_samples == 1
    _close(p2)
    assert not (sub / "local_audit.jsonl").exists() or _rows(sub / "local_audit.jsonl") == []


def test_swap_position_exception_never_reaches_handle_log(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "quote_signal", _Quotes())
    p = _make_pipeline(tmp_path)  # audit
    monkeypatch.setattr(p, "_note_swap_position_impl", _boom)
    assert len(_fire(p, 100)) == 1  # the order flow is untouched
    assert p.prescreen_stats.prescreen_estimate_errors >= 2  # one per applied log
    _close(p)
    (row,) = _rows(tmp_path / "local_audit.jsonl")
    assert row["later_same_block_swap_cheap"] is False  # no positions recorded -> "nothing seen later"


# ---- MINOR 4: stale after enqueue ------------------------------------------------------------------------------------
def test_pass_signal_dropped_as_stale_at_the_worker_is_counted_then_stale(tmp_path, monkeypatch):
    gate = threading.Event()
    started = threading.Event()

    def blocking_quote(**kw: Any) -> QuoteResult:
        started.set()
        gate.wait(10)
        return _fake_quote()

    monkeypatch.setattr(pm, "quote_signal", blocking_quote)
    p = _on_pipeline(tmp_path, async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=8, max_quote_lag_blocks=5,
                     quote_scheduler="fifo")
    p._prescreen_estimate = lambda *a, **k: dict(POS)
    ps = p.prescreen_stats
    _fire(p, 100)  # #1 -> the worker (blocked)
    assert started.wait(5)
    _fire_b(p, 101)  # #2 waits in the queue
    assert (ps.prescreen_pass_positive, ps.prescreen_pass_then_stale) == (2, 0)
    p.feed_head = 5000  # the chain moved on: #2 is stale when the worker dequeues it
    gate.set()
    assert _wait(lambda: (p.pump_quote_results(), ps.prescreen_pass_then_stale >= 1)[1])
    assert (ps.prescreen_pass_positive, ps.prescreen_pass_then_stale, ps.prescreen_pass_then_dropped) == (1, 1, 0)
    assert p.stats.signals_dropped_stale >= 1
    _close(p)
