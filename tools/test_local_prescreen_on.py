#!/usr/bin/env python3
"""
tools/test_local_prescreen_on.py -- R20-LPON unit and regression tests for --local-prescreen on mode.

Test groups:
  1. Prescreen margin formula & boundary tests (prescreen_margin_usd, prescreen_decide).
  2. Untrusted signal pass-through vs deterministic drop (UNSUPPORTED_V2_FACTORY).
  3. Hooked V4 policies: pass vs drop.
  4. Holdout sampling reproducibility and coverage (fixed seed, 0% vs 100%).
  5. Pipeline on-mode integration:
     - Positive pass -> goes to quote queue, ShadowOrder has local_prescreen_decision="pass".
     - Drop -> not in quote queue, DROPPED_LOCAL_PRESCREEN incremented, sampled to local_audit.jsonl.
     - Untrusted pass -> ShadowOrder has local_prescreen_decision="untrusted_pass".
     - Budget skip pass -> ShadowOrder has untrusted_pass, untrusted_pass_budget incremented.
     - Holdout pass -> ShadowOrder has local_prescreen_decision="holdout".
     - stats_summary / run_summary contains local_prescreen on-mode info.
  6. analyze_local_audit.py on-mode analytics (pass rate, holdout false-drop rate, Wilson interval).
  7. Stratification & comparability in reporting tools:
     - daily_report: single on-mode vs mixed local_prescreen sub-reports.
     - sensitivity: single on-mode vs mixed local_prescreen UNKNOWN gate2_strict.
     - gate_check: single on-mode vs mixed session / different modes UNKNOWN gates 1-3.
"""
from __future__ import annotations

import json
import random
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import pytest

import tools.shadow.pipeline as pm
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.analyze_local_audit import (
    compute_wilson_interval,
    parse_audit_file,
    render_markdown_report,
)
from tools.shadow.local_quote import (
    LocalPrescreenResult,
    prescreen_decide,
    prescreen_margin_usd,
)
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.quote import QuoteResult
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter
from tools.test_shadow_gate_check import _write_session_dir
from tools.test_shadow_quote_scheduler import _cl_order, _closing_for

TOK0 = WETH_ADDR
TOK1 = USDG_ADDR
POOL_A = "0x" + "aa" * 20
POOL_B = "0x" + "bb" * 20
FEE_TABLE = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"


# ---------------------------------------------------------------------------
# Group 1: Prescreen margin formula & boundary tests
# ---------------------------------------------------------------------------
def test_prescreen_margin_usd_formula():
    """Verify margin = max(m_abs_usd, m_bps * size_usd / 10000)."""
    # Default parameters: m_abs=0.02, m_bps=5.0
    # 1) size_usd = 100: bps part = 100 * 5 / 10000 = 0.05; max(0.02, 0.05) = 0.05
    assert pytest.approx(prescreen_margin_usd(100.0, 0.02, 5.0)) == 0.05

    # 2) size_usd = 10: bps part = 10 * 5 / 10000 = 0.005; max(0.02, 0.005) = 0.02
    assert pytest.approx(prescreen_margin_usd(10.0, 0.02, 5.0)) == 0.02

    # 3) size_usd = 40: bps part = 40 * 5 / 10000 = 0.02; max(0.02, 0.02) = 0.02
    assert pytest.approx(prescreen_margin_usd(40.0, 0.02, 5.0)) == 0.02

    # 4) size_usd = 0: margin = 0.02
    assert pytest.approx(prescreen_margin_usd(0.0, 0.02, 5.0)) == 0.02

    # 5) size_usd < 0: clamped/returns m_abs
    assert pytest.approx(prescreen_margin_usd(-50.0, 0.02, 5.0)) == 0.02

    # 6) Custom zeros
    assert pytest.approx(prescreen_margin_usd(1000.0, 0.0, 0.0)) == 0.0


def test_prescreen_decide_margin_boundary():
    """Test additive margin boundary: local_net >= thr - margin."""
    # thr = 0.10, size = 100, m_abs=0.02, m_bps=5.0 -> margin = 0.05 -> threshold = 0.05
    rng = random.Random(42)

    # local_net == 0.05 exact boundary -> pass
    res_exact = LocalPrescreenResult(ok=True, reason="OK", dir1_net_usd=0.05, dir1_size_usd=100.0)
    dec, is_holdout, max_net, margin, _ = prescreen_decide(
        res_exact, min_net_profit_usd=0.10, m_abs_usd=0.02, m_bps=5.0, holdout_pct=0.0, rng=rng,
    )
    assert dec == "pass"
    assert is_holdout is False
    assert pytest.approx(max_net) == 0.05
    assert pytest.approx(margin) == 0.05

    # local_net == 0.05 + 1e-6 -> pass
    res_above = LocalPrescreenResult(ok=True, reason="OK", dir1_net_usd=0.050001, dir1_size_usd=100.0)
    dec, is_holdout, _, _, _ = prescreen_decide(
        res_above, min_net_profit_usd=0.10, m_abs_usd=0.02, m_bps=5.0, holdout_pct=0.0, rng=rng,
    )
    assert dec == "pass"

    # local_net == 0.05 - 1e-6 -> drop (with holdout_pct=0)
    res_below = LocalPrescreenResult(ok=True, reason="OK", dir1_net_usd=0.049999, dir1_size_usd=100.0)
    dec, is_holdout, _, _, _ = prescreen_decide(
        res_below, min_net_profit_usd=0.10, m_abs_usd=0.02, m_bps=5.0, holdout_pct=0.0, rng=rng,
    )
    assert dec == "drop"
    assert is_holdout is False

    # Two directions: dir1 is bad (-1.0), dir2 is good (0.06 >= 0.05) -> pass
    res_two_dirs = LocalPrescreenResult(
        ok=True, reason="OK",
        dir1_net_usd=-1.0, dir1_size_usd=100.0,
        dir2_net_usd=0.06, dir2_size_usd=100.0,
    )
    dec, _, max_net, _, _ = prescreen_decide(
        res_two_dirs, min_net_profit_usd=0.10, m_abs_usd=0.02, m_bps=5.0, holdout_pct=0.0, rng=rng,
    )
    assert dec == "pass"
    assert pytest.approx(max_net) == 0.06


def test_prescreen_decide_accepts_dict():
    """prescreen_decide should accept dict from local audit row or LocalPrescreenResult."""
    audit_dict = {
        "ok": True,
        "dir1_net_usd": 0.20,
        "dir1_size_usd": 50.0,
        "partial_grid_reason": None,  # R20-LPON-FIX2: a dict with no grid information cannot be judged -> untrusted
    }
    dec, is_h, max_net, margin, _ = prescreen_decide(
        audit_dict, min_net_profit_usd=0.10, m_abs_usd=0.02, m_bps=5.0, holdout_pct=0.0,
    )
    assert dec == "pass"
    assert is_h is False
    assert pytest.approx(max_net) == 0.20


# ---------------------------------------------------------------------------
# Group 2: Untrusted signal pass-through vs deterministic drop
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("reason", [
    "LOCAL_STATE_NOT_INITIALIZED",
    "UNVERIFIED_V2_FEE",
    "MISSING_TICK_BITMAP",
    "WINDOW_STALE",
    "ESTIMATE_EXCEPTION",
])
def test_prescreen_untrusted_always_pass(reason: str):
    """Untrusted signals must always be passed through (untrusted_pass)."""
    res = LocalPrescreenResult(
        ok=False,
        reason=reason,
        dir1_net_usd=-1000.0,  # Highly negative, would otherwise be dropped
        dir1_size_usd=100.0,
    )
    dec, is_holdout, _, _, dec_reason = prescreen_decide(res, min_net_profit_usd=0.10, holdout_pct=0.0)
    assert dec == "untrusted_pass"
    assert is_holdout is False
    assert reason in dec_reason


def test_prescreen_unsupported_v2_factory_drops():
    """UNSUPPORTED_V2_FACTORY is deterministically non-tradeable -> drop."""
    res = LocalPrescreenResult(
        ok=False,
        reason="UNSUPPORTED_V2_FACTORY:0x1234",
        dir1_net_usd=10.0,
        dir1_size_usd=100.0,
    )
    dec, is_h, _, _, reason = prescreen_decide(res, min_net_profit_usd=0.10, holdout_pct=0.0)
    assert dec == "drop"
    assert is_h is False
    assert "UNSUPPORTED_V2_FACTORY" in reason


# ---------------------------------------------------------------------------
# Group 3: Hooked V4 policies
# ---------------------------------------------------------------------------
def test_prescreen_hooked_v4_pass_policy():
    """Hooked V4 with policy 'pass' should pass as untrusted_pass."""
    res = LocalPrescreenResult(
        ok=True,
        reason="OK",
        dir1_net_usd=-50.0,
        dir1_size_usd=100.0,
    )
    dec, is_holdout, _, _, reason = prescreen_decide(
        res, is_hooked=True, hooked_policy="pass", min_net_profit_usd=0.10, holdout_pct=0.0,
    )
    assert dec == "untrusted_pass"
    assert is_holdout is False
    assert "HOOKED_V4_POLICY_PASS" in reason


def test_prescreen_hooked_v4_drop_policy():
    """Hooked V4 with policy 'drop' should be dropped if holdout_pct=0."""
    res = LocalPrescreenResult(
        ok=True,
        reason="OK",
        dir1_net_usd=50.0,  # Even if positive, policy 'drop' overrides
        dir1_size_usd=100.0,
    )
    dec, is_holdout, _, _, reason = prescreen_decide(
        res, is_hooked=True, hooked_policy="drop", min_net_profit_usd=0.10, holdout_pct=0.0,
    )
    assert dec == "drop"
    assert is_holdout is False
    assert "HOOKED_V4_POLICY_DROP" in reason


# ---------------------------------------------------------------------------
# Group 4: Holdout sampling reproducibility and coverage
# ---------------------------------------------------------------------------
def test_prescreen_holdout_deterministic_with_seed():
    """Fixed RNG seed ensures identical holdout sequence."""
    res = LocalPrescreenResult(ok=True, reason="OK", dir1_net_usd=-10.0, dir1_size_usd=100.0)

    # Run 100 trials with seed 12345
    rng1 = random.Random(12345)
    decisions1 = [prescreen_decide(res, min_net_profit_usd=0.10, holdout_pct=10.0, rng=rng1)[0] for _ in range(100)]

    rng2 = random.Random(12345)
    decisions2 = [prescreen_decide(res, min_net_profit_usd=0.10, holdout_pct=10.0, rng=rng2)[0] for _ in range(100)]

    assert decisions1 == decisions2
    # Check that both 'holdout' and 'drop' occurred
    assert "holdout" in decisions1
    assert "drop" in decisions1


def test_prescreen_holdout_extrema():
    """0% holdout never holds out; 100% holdout always holds out on dropped signals."""
    res = LocalPrescreenResult(ok=True, reason="OK", dir1_net_usd=-10.0, dir1_size_usd=100.0)
    rng = random.Random(42)

    # 0% holdout -> 50 drops, 0 holdouts
    for _ in range(50):
        dec, is_h, _, _, _ = prescreen_decide(res, min_net_profit_usd=0.10, holdout_pct=0.0, rng=rng)
        assert dec == "drop"
        assert is_h is False

    # 100% holdout -> 50 holdouts, 0 drops
    for _ in range(50):
        dec, is_h, _, _, _ = prescreen_decide(res, min_net_profit_usd=0.10, holdout_pct=100.0, rng=rng)
        assert dec == "holdout"
        assert is_h is True


# ---------------------------------------------------------------------------
# Group 5: Pipeline on-mode integration
# ---------------------------------------------------------------------------
def _v2_meta(pool: str) -> Dict[str, Any]:
    return {"pool": pool, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1",
            "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str = "0xa") -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data, "blockNumber": hex(block_number),
            "transactionHash": tx_hash, "logIndex": "0x0", "blockHash": "0x" + "ab" * 32}


def _fake_quote(direction: int = 1, size: int = 100 * 10**6, gross: int = 5 * 10**6) -> QuoteResult:
    return QuoteResult(
        ok=True, reason="OK", direction=direction, size_quote_units=size, leg1_out=50 * 10**18,
        leg2_out=size + gross, gross_profit_quote_units=gross, tok_quote=TOK1, tok_quote_decimals=6, tok_base=TOK0,
    )


def test_pipeline_on_mode_pass_and_drop_lifecycle(tmp_path, monkeypatch):
    """Verify on-mode end-to-end lifecycle for passing, dropping, budget skip, and stats."""
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: _fake_quote())
    orders_path = tmp_path / "orders.jsonl"
    audit_path = tmp_path / "local_audit.jsonl"
    signals_path = tmp_path / "signals.jsonl"

    cfg = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test-on",
        quote_mode="rpc",
        local_prescreen="on",
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=0.10,
        local_audit_path=audit_path,
        signals_jsonl_path=signals_path,
        prescreen_m_abs_usd=0.02,
        prescreen_m_bps=5.0,
        prescreen_holdout_pct=0.0,  # No holdout for this test
        prescreen_drop_sample_pct=100.0,  # 100% dropped samples written for inspection
    )

    client = MagicMock()
    client.raw_call.return_value = {"ok": True, "result": "0x0"}

    writer = AtomicRotatingJsonlWriter(orders_path)
    watchlist = {POOL_A: _v2_meta(POOL_A), POOL_B: _v2_meta(POOL_B)}
    pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=cfg)

    # Mock quote_signal to return profitable fake quote
    pipeline.quote_signal = MagicMock(return_value=_fake_quote())

    # Case A: Mock _prescreen_estimate to return positive pass
    pipeline._prescreen_estimate = MagicMock(return_value={
        "ok": True, "reason": "OK", "dir1_net_usd": 0.50, "dir1_size_usd": 100.0, "partial_grid_reason": None,
    })

    # Fire sync logs that detect a signal
    pipeline.handle_log(_sync_log(POOL_A, 100, 10_000 * 10**18, 20_000_000 * 10**6, "0xa"), 1)
    pipeline.handle_log(_sync_log(POOL_B, 100, 10_000 * 10**18, 22_000_000 * 10**6, "0xb"), 2)

    # Let quote queue drain
    time.sleep(0.1)
    assert pipeline.stats.quotes_attempted >= 1
    assert pipeline.prescreen_stats.prescreen_pass_positive >= 1

    # Case B: Mock _prescreen_estimate to return a drop
    pipeline._prescreen_estimate = MagicMock(return_value={
        "ok": True, "reason": "OK", "dir1_net_usd": -0.20, "dir1_size_usd": 100.0, "partial_grid_reason": None,
    })

    dropped_before = pipeline.stats.signals_dropped_local_prescreen
    pipeline.handle_log(_sync_log(POOL_B, 101, 10_000 * 10**18, 23_000_000 * 10**6, "0xc"), 3)
    time.sleep(0.1)

    assert pipeline.stats.signals_dropped_local_prescreen == dropped_before + 1
    assert pipeline.prescreen_stats.prescreen_dropped >= 1
    assert pipeline.stats.signals_dropped_local_prescreen_by_type.get("v2/v2", 0) >= 1

    # Case C: Untrusted signal
    pipeline._prescreen_estimate = MagicMock(return_value={
        "ok": False, "reason": "LOCAL_STATE_NOT_INITIALIZED", "dir1_net_usd": -50.0, "dir1_size_usd": 100.0,
    })
    pipeline.handle_log(_sync_log(POOL_B, 102, 10_000 * 10**18, 24_000_000 * 10**6, "0xd"), 4)
    time.sleep(0.1)
    assert pipeline.prescreen_stats.prescreen_pass_untrusted >= 1

    # Case D: Holdout signal
    pipeline.config.prescreen_holdout_pct = 100.0
    pipeline._prescreen_estimate = MagicMock(return_value={
        "ok": True, "reason": "OK", "dir1_net_usd": -0.30, "dir1_size_usd": 100.0, "partial_grid_reason": None,
    })
    pipeline.handle_log(_sync_log(POOL_B, 103, 10_000 * 10**18, 25_000_000 * 10**6, "0xe"), 5)
    time.sleep(0.1)
    assert pipeline.prescreen_stats.prescreen_pass_holdout >= 1

    # Case E: Budget skip (None returned from _prescreen_estimate)
    pipeline.config.prescreen_holdout_pct = 0.0
    pipeline._prescreen_estimate = MagicMock(return_value=None)
    budget_skip_before = pipeline.prescreen_stats.untrusted_pass_budget
    pipeline.handle_log(_sync_log(POOL_B, 104, 10_000 * 10**18, 26_000_000 * 10**6, "0xf"), 6)
    time.sleep(0.1)
    assert pipeline.prescreen_stats.untrusted_pass_budget == budget_skip_before + 1
    assert pipeline.prescreen_stats.prescreen_pass_untrusted >= 2

    # Close pipeline
    pipeline.shutdown_quote_workers()
    pipeline.writer.close()
    pipeline.close()

    # Verify orders written have local_prescreen_decision field
    orders = [json.loads(line) for line in orders_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    decisions = [o.get("local_prescreen_decision") for o in orders]
    assert "pass" in decisions
    assert "untrusted_pass" in decisions
    assert "holdout" in decisions

    # Verify audit file was written with both pass and drop rows
    assert audit_path.exists()
    audit_rows = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    audit_decs = [r.get("decision") for r in audit_rows]
    assert "pass" in audit_decs
    assert "drop" in audit_decs
    assert "untrusted_pass" in audit_decs
    assert "holdout" in audit_decs

    # Verify summary
    summary = pipeline.stats_summary()
    assert "local_prescreen" in summary
    assert summary["local_prescreen"]["mode"] == "on"
    assert summary["local_prescreen"]["signals_dropped_local_prescreen"] >= 1
    assert summary["local_prescreen"]["untrusted_pass_budget"] >= 1


# ---------------------------------------------------------------------------
# Group 6: analyze_local_audit.py on-mode analytics
# ---------------------------------------------------------------------------
def test_compute_wilson_interval():
    """Verify Wilson interval computation and boundary behaviors."""
    # 0 successes out of 10
    lb0, ub0 = compute_wilson_interval(0, 10)
    assert lb0 == 0.0
    assert 0.0 < ub0 < 1.0

    # 10 successes out of 10
    lb10, ub10 = compute_wilson_interval(10, 10)
    assert 0.0 < lb10 < 1.0
    assert ub10 == 1.0

    # 5 out of 10
    lb5, ub5 = compute_wilson_interval(5, 10)
    assert 0.0 < lb5 < 0.5
    assert 0.5 < ub5 < 1.0

    # Zero sample size
    assert compute_wilson_interval(0, 0) == (0.0, 0.0)


def test_analyze_local_audit_on_mode(tmp_path):
    """Verify parse_audit_file and render_markdown_report for on-mode data."""
    audit_file = tmp_path / "local_audit.jsonl"
    rows = [
        # Pass row
        {"ts": 1000.0, "decision": "pass", "trusted": True, "onchain_ok": True, "onchain_net_usd": 0.25, "local_net_profit_usd": 0.20, "pair_strata": "V2_V2"},
        # Untrusted pass row
        {"ts": 1001.0, "decision": "untrusted_pass", "trusted": False, "onchain_ok": True, "onchain_net_usd": 0.05, "local_net_profit_usd": -0.01, "pair_strata": "V2_V2"},
        # Holdout row with chain profit >= $0.10 (false drop!)
        {"ts": 1002.0, "decision": "holdout", "holdout": True, "local_reason": "OK", "trusted": True, "onchain_ok": True, "onchain_net_usd": 0.15, "local_net_profit_usd": -0.05, "pair_strata": "V2_V2"},
        # Holdout row with chain profit < $0.10 (true drop)
        {"ts": 1003.0, "decision": "holdout", "holdout": True, "local_reason": "OK", "trusted": True, "onchain_ok": True, "onchain_net_usd": -0.05, "local_net_profit_usd": -0.05, "pair_strata": "V2_V2"},
        # Drop row
        {"ts": 1004.0, "decision": "drop", "trusted": True, "local_net_profit_usd": -0.10, "drop_sample_pct": 10.0, "pair_strata": "V2_V2"},
    ]
    with audit_file.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    res = parse_audit_file(audit_file)
    assert res.get("is_on_mode") is True
    on_stats = res["strata"]["ALL"].get("on_mode")
    assert on_stats is not None
    assert on_stats["n_pass"] == 2  # pass + untrusted_pass
    assert on_stats["n_holdout"] == 2
    assert on_stats["n_drop_sampled"] == 1
    assert on_stats["holdout_samples_n"] == 2
    assert on_stats["holdout_false_drop_k"] == 1  # Exactly 1 holdout with onchain >= $0.10
    assert pytest.approx(on_stats["holdout_false_drop_rate"]) == 0.50

    md = render_markdown_report(res)
    assert "在线预筛模式统计 (On-Mode Prescreen Analysis)" in md
    assert "holdout 样本" in md
    assert "Wilson 95% 置信区间" in md


# ---------------------------------------------------------------------------
# Group 7: Stratification & comparability in reporting tools
# ---------------------------------------------------------------------------
def _lpon_session(dir_: Path, prescreen_decisions: List[Optional[str]], run_summary_prescreen: Any = "auto"):
    """Creates a session directory conforming to standard shadow schema."""
    orders, closings = [], []
    for i, pdec in enumerate(prescreen_decisions):
        o = _cl_order(i, 500 + i, POOL_A, f"0xA{i}")
        if pdec is not None:
            o["local_prescreen_decision"] = pdec
        orders.append(o)
        closings.append(_closing_for(o))
    arrivals = [{"block_number": b, "source": "block_clock", "arrival_utc": 99.0 + (b - 499)}
                for b in range(499, 530)]
    _write_session_dir(dir_, orders, closings, arrivals)
    summary: Dict[str, Any] = {"stats": {}}
    if run_summary_prescreen == "auto":
        # If any order has local_prescreen_decision, it's an on run; else off
        mode = "on" if any(p is not None for p in prescreen_decisions) else "off"
        summary["local_prescreen"] = {"mode": mode}
    elif run_summary_prescreen:
        summary["local_prescreen"] = {"mode": run_summary_prescreen}
    (dir_ / "run_summary.json").write_text(json.dumps(summary), encoding="utf-8")


def test_daily_report_on_mode_single_and_mixed(tmp_path):
    from tools.shadow.daily_report import build_report, render_markdown

    # Single mode: on
    single_dir = tmp_path / "single_on"
    _lpon_session(single_dir, ["pass", "holdout"])

    rep = build_report(single_dir)
    assert rep.get("mixed_local_prescreen") is not True
    assert rep["local_prescreen"]["mode"] == "on"
    md = render_markdown(rep)
    assert "本地预筛 (local_prescreen, R20-LPON)" in md
    assert "不能直接比较或合并" in md

    # Mixed mode: some on (with decision), some off (no decision)
    mixed_dir = tmp_path / "mixed"
    _lpon_session(mixed_dir, ["pass", None], run_summary_prescreen=None)

    rep_mixed = build_report(mixed_dir)
    assert rep_mixed.get("mixed_local_prescreen") is True
    assert "by_local_prescreen" in rep_mixed
    assert set(rep_mixed["by_local_prescreen"]) == {"off+audit", "on"}  # R20-LPON-FIX: populations (off and audit are one)
    md_mixed = render_markdown(rep_mixed)
    assert "WARNING (local_prescreen 混合)" in md_mixed
    assert "local_prescreen = on" in md_mixed
    assert "local_prescreen = off" in md_mixed


def test_sensitivity_on_mode_single_and_mixed(tmp_path):
    from tools.shadow.sensitivity import render_markdown_for_report, run_sensitivity

    # Single mode: on
    single_dir = tmp_path / "sens_on"
    _lpon_session(single_dir, ["pass"])

    report, run_data = run_sensitivity(single_dir, (30.0,))
    assert report["local_prescreen"]["mode"] == "on"
    assert "30.0" in report["submit_latency_ms_results"]
    md = render_markdown_for_report(single_dir, run_data, report)
    assert "local_prescreen (orders in this report): {'on': 1}" in md

    # Mixed mode
    mixed_dir = tmp_path / "sens_mixed"
    _lpon_session(mixed_dir, ["pass", None], run_summary_prescreen=None)

    report_mixed, run_data_mixed = run_sensitivity(mixed_dir, (30.0,))
    assert report_mixed["local_prescreen"]["mixed"] is True
    assert report_mixed["submit_latency_ms_results"] == {}
    assert set(report_mixed["by_local_prescreen"]) == {"off+audit", "on"}  # R20-LPON-FIX: populations
    assert report_mixed["gate2_strict"]["verdict"] == "UNKNOWN"
    md_mixed = render_markdown_for_report(mixed_dir, run_data_mixed, report_mixed)
    assert "WARNING" in md_mixed
    assert "local_prescreen = on" in md_mixed
    assert "local_prescreen = off" in md_mixed


def test_gate_check_on_mode_single_and_mixed(tmp_path):
    from tools.shadow.gate_check import build_gate_report, render_markdown

    # Single mode: on
    s1 = tmp_path / "s1"
    _lpon_session(s1, ["pass", "pass"])

    report = build_gate_report([s1])
    assert report["local_prescreen_modes"] == ["on"]
    assert report["local_prescreen_gate_block"] is None

    # Mixed session
    s_mixed = tmp_path / "s_mixed"
    _lpon_session(s_mixed, ["pass", None], run_summary_prescreen=None)

    rep_mixed = build_gate_report([s_mixed])
    assert rep_mixed["decision"] == "NO-GO"
    for g in ("1", "2", "3"):
        assert rep_mixed["gates"][g]["verdict"] == "UNKNOWN"
        assert "local_prescreen" in rep_mixed["gates"][g]["note"]
    md = render_markdown(rep_mixed)
    assert "门槛 1-3 判定为 UNKNOWN" in md
    assert "local_prescreen" in md

    # Two sessions with different modes (one off, one on)
    s_off = tmp_path / "s_off"
    _lpon_session(s_off, [None, None])

    rep_diff = build_gate_report([s1, s_off])
    assert rep_diff["local_prescreen_modes"] == ["off", "on"]
    assert rep_diff["decision"] == "NO-GO"
    for g in ("1", "2", "3"):
        assert rep_diff["gates"][g]["verdict"] == "UNKNOWN"
        assert "different local_prescreen modes" in rep_diff["local_prescreen_gate_block"]
