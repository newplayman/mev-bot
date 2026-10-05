#!/usr/bin/env python3
"""
tools/test_shadow_s8.py -- R20-S8 (r20/s8-prep): zero-network tests for

  1. --skip-hooked-signals (off = byte-identical, on = skipped after judge_pair / before signals_detected)
  2. --eth-price-exclude-hooked
  3. observability fields (order is_hooked_*/rate_limit_wait_ms, stats quotes_attempted_by_type, ...)
  4. min_net_profit_usd registration (run_summary) and offline-report consistency (gate_check / daily_report /
     sensitivity / analyze_local_audit)
  5. default-parameter output stays byte-for-byte the pre-S8 shape (the lpaudit off-mode baseline snapshot test in
     test_local_prescreen_audit.py is the full-snapshot guard; here: raw JSON lines / summary keys).
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.shadow.pipeline as pm  # noqa: E402
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR  # noqa: E402
from tools.shadow.pipeline import PipelineConfig, SignalPipeline  # noqa: E402
from tools.shadow.provider import JsonRpcHttpClient, ProviderConfig, RpcRateLimiter  # noqa: E402
from tools.shadow.quote import QuoteResult  # noqa: E402
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, read_shadow_orders  # noqa: E402

POOL_A = "0x" + "a1" * 20
POOL_B = "0x" + "b2" * 20
POOL_C = "0x" + "c3" * 20
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
HOOKS = "0x" + "d1" * 20
S8_ORDER_KEYS = {"is_hooked_cheap", "is_hooked_expensive", "rate_limit_wait_ms"}


def _meta(pool: str, hooked: bool = False, v4: bool = False) -> Dict[str, Any]:
    m: Dict[str, Any] = {"pool": pool, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30, "is_v3": False,
                         "is_v4": v4 or hooked, "usd_volume": 1_000_000.0}
    if v4 or hooked:
        m["hooks"] = HOOKS if hooked else "0x" + "00" * 20
        m["tickSpacing"] = 60
    return m


def _sync_log(pool: str, block: int, r0: int, r1: int, tx: str = "0xa") -> dict:
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data, "blockNumber": hex(block),
            "transactionHash": tx, "logIndex": "0x0", "blockHash": "0x" + "ab" * 32}


def _fire(p: SignalPipeline, block: int, cheap: str = POOL_A, exp: str = POOL_B) -> list:
    p.handle_log(_sync_log(cheap, block, 10_000 * 10**18, 20_000_000 * 10**6, "0xa"), 0)
    return p.handle_log(_sync_log(exp, block, 10_000 * 10**18, 21_000_000 * 10**6, "0xb"), 0)


def _ok_quote(gross: int = 10**16) -> QuoteResult:
    return QuoteResult(ok=True, reason="OK", size_quote_units=10**18, direction=0, leg1_out=10**18, leg2_out=10**18,
                       gross_profit_quote_units=gross, tok_quote=USDG_ADDR, tok_base=WETH_ADDR, tok_quote_decimals=6)


class _Client:
    def __init__(self) -> None:
        self.calls: List[Any] = []

    def call_raw(self, method, params):  # pragma: no cover
        self.calls.append(method)
        return {"ok": False, "error": "no network"}


class _WaitClient(_Client):
    """Fake client exposing the per-thread limiter-wait hooks of JsonRpcHttpClient."""

    def __init__(self) -> None:
        super().__init__()
        self._tls = threading.local()

    def reset_thread_rate_limit_wait(self) -> None:
        self._tls.v = 0.0

    def thread_rate_limit_wait_ms(self) -> float:
        return getattr(self._tls, "v", 0.0)

    def set_wait(self, v: float) -> None:
        self._tls.v = v


def _make(tmp_path: Path, watchlist, client=None, **cfg):
    kw: Dict[str, Any] = dict(eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t",
                              min_net_profit_usd=-1e18, signals_jsonl_path=tmp_path / "dropped_signals.jsonl",
                              max_quote_lag_blocks=1000)
    kw.update(cfg)
    w = AtomicRotatingJsonlWriter(tmp_path / "o.jsonl")
    p = SignalPipeline(watchlist=watchlist, client=client or _Client(), writer=w, config=PipelineConfig(**kw))
    return p, w


@pytest.fixture
def quote_calls(monkeypatch):
    calls: List[Any] = []

    def _q(**kw):
        calls.append(kw["signal"].block_number)
        c = kw["client"]
        if hasattr(c, "set_wait"):
            c.set_wait(12.5)
        return _ok_quote()

    monkeypatch.setattr(pm, "quote_signal", _q)
    return calls


def _norm(o: Any) -> Any:
    """Drop wall-clock-derived keys (recursively), the arbplan/calldata blobs and the S8-only order keys."""
    if isinstance(o, dict):
        return {k: _norm(v) for k, v in o.items()
                if not (k.endswith("_utc") or k in ("arb_executor_v1_calldata", "arb_plan") or k in S8_ORDER_KEYS)}
    if isinstance(o, list):
        return [_norm(v) for v in o]
    return o


def _lines(path: Path) -> List[str]:
    return [x for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# ===========================================================================
# 1. --skip-hooked-signals
# ===========================================================================
HOOKED_WL = {POOL_A: _meta(POOL_A), POOL_B: _meta(POOL_B, hooked=True)}


def test_skip_hooked_off_still_trades_hooked_pair_and_keeps_pre_s8_shape(tmp_path, quote_calls):
    p, w = _make(tmp_path, HOOKED_WL)
    orders = _fire(p, 100)
    w.close()
    assert len(orders) == 1 and len(quote_calls) == 1
    assert p.stats.signals_detected == 1 and p.stats.signals_detected_by_type == {"v2/v4h": 1}
    summary = p.stats_summary()
    for k in ("signals_skipped_hooked", "signals_skipped_hooked_by_type", "quotes_attempted_by_type",
              "quotes_below_min_net_profit"):
        assert k not in summary["stats"], k  # pre-S8 PipelineStats shape
    assert "min_net_profit_usd" not in summary
    raw = json.loads(_lines(tmp_path / "o.jsonl")[0])
    assert not (S8_ORDER_KEYS & set(raw)), "S8 order keys must not be written by default"
    p.close()


def test_skip_hooked_on_skips_before_signals_detected_and_writes_nothing(tmp_path, quote_calls):
    p, w = _make(tmp_path, HOOKED_WL, skip_hooked_signals=True)
    assert _fire(p, 100) == [] and _fire(p, 101) == []
    w.close()
    assert quote_calls == []  # nothing quoted
    st = p.stats
    n_skipped = st.signals_skipped_hooked
    assert n_skipped >= 2  # every judge_pair signal of the hooked pair (the same sequence detects n_skipped signals off)
    assert st.signals_skipped_hooked_by_type == {"v2/v4h": n_skipped}
    assert st.signals_detected == 0 and st.signals_detected_by_type == {}
    assert st.shadow_orders_written == 0 and st.quotes_attempted == 0
    assert st.signals_dropped_stale == 0 and st.signals_dropped_queue_full == 0
    assert not (tmp_path / "dropped_signals.jsonl").exists() or _lines(tmp_path / "dropped_signals.jsonl") == []
    assert read_shadow_orders(tmp_path / "o.jsonl") == []
    s = p.stats_summary()["stats"]
    assert s["signals_skipped_hooked"] == n_skipped and s["signals_skipped_hooked_by_type"] == {"v2/v4h": n_skipped}
    # the hooked pool stays on the watchlist and its state keeps updating (pricing reference / local state)
    assert POOL_B in p.watchlist and POOL_B in p.store.states
    p.close()


def test_skip_hooked_on_buckets_by_pool_type(tmp_path, quote_calls):
    wl = {POOL_A: _meta(POOL_A, v4=True), POOL_B: _meta(POOL_B, hooked=True), POOL_C: _meta(POOL_C)}
    p, w = _make(tmp_path, wl, skip_hooked_signals=True)
    _fire(p, 100, cheap=POOL_A, exp=POOL_B)  # v4 / v4h
    _fire(p, 101, cheap=POOL_C, exp=POOL_B)  # v2 / v4h
    orders = _fire(p, 102, cheap=POOL_A, exp=POOL_C)  # v4 / v2: NOT hooked -> traded
    w.close()
    assert len(orders) == 1
    assert set(p.stats.signals_skipped_hooked_by_type) == {"v4/v4h", "v2/v4h"}
    assert sum(p.stats.signals_skipped_hooked_by_type.values()) == p.stats.signals_skipped_hooked
    assert set(p.stats.signals_detected_by_type) == {"v2/v4"}  # only the non-hooked pair was counted as detected
    p.close()


def test_skip_hooked_on_without_hooked_pools_equals_off_except_s8_keys(tmp_path, quote_calls):
    wl = {POOL_A: _meta(POOL_A), POOL_B: _meta(POOL_B)}
    runs = {}
    for label, extra in (("off", {}), ("on", {"skip_hooked_signals": True})):
        d = tmp_path / label
        d.mkdir()
        p, w = _make(d, wl, **extra)
        for b in (100, 101, 102):
            _fire(p, b)
        w.close()
        stats = p.stats_summary()["stats"]
        p.close()
        orders = []
        for ln in _lines(d / "o.jsonl"):
            orders.append(_norm(json.loads(ln)))
        for k in ("signals_skipped_hooked", "signals_skipped_hooked_by_type", "quotes_attempted_by_type",
                  "quotes_below_min_net_profit", "quote_queue_depth_samples"):
            stats.pop(k, None)
        runs[label] = (orders, stats)
    assert runs["off"][0] and runs["off"] == runs["on"]


# ===========================================================================
# 2. --eth-price-exclude-hooked
# ===========================================================================
def _eth_source(tmp_path, wl, hooked_fresher: bool, **cfg) -> Any:
    p, w = _make(tmp_path, wl, **cfg)
    p.handle_log(_sync_log(POOL_A, 100, 10_000 * 10**18, 20_000_000 * 10**6, "0xa"), 0)
    p.handle_log(_sync_log(POOL_B, 100, 10_000 * 10**18, 20_000_000 * 10**6, "0xb"), 0)
    now = time.time()
    p.store.states[POOL_A].updated_wall_utc = now + (0 if hooked_fresher else 10)
    p.store.states[POOL_B].updated_wall_utc = now + (10 if hooked_fresher else 0)
    p._maybe_refresh_market_refs(now_monotonic=time.monotonic() + 10_000)
    src = p.last_market_refs.get("eth_price_source_pool")
    w.close()
    p.close()
    return src


def test_eth_price_source_default_may_pick_hooked_pool(tmp_path):
    assert _eth_source(tmp_path, HOOKED_WL, hooked_fresher=True) == POOL_B  # pre-S8 behaviour, unchanged


def test_eth_price_exclude_hooked_never_picks_hooked_pool(tmp_path):
    assert _eth_source(tmp_path, HOOKED_WL, hooked_fresher=True, eth_price_exclude_hooked=True) == POOL_A
    d = tmp_path / "x"
    d.mkdir()
    assert _eth_source(d, HOOKED_WL, hooked_fresher=False, eth_price_exclude_hooked=True) == POOL_A


def test_eth_price_exclude_hooked_keeps_hooked_refs_when_no_other_exists(tmp_path, caplog):
    wl = {POOL_A: _meta(POOL_A, hooked=True), POOL_B: _meta(POOL_B, hooked=True)}
    with caplog.at_level("WARNING"):
        src = _eth_source(tmp_path, wl, hooked_fresher=True, eth_price_exclude_hooked=True)
    assert src == POOL_B  # better a hooked reference than MISSING_ETH_PRICE for the whole run
    assert any("every WETH/stable pricing-reference pool is hooked" in r.message for r in caplog.records)


def test_eth_price_exclude_hooked_treats_unknown_hooks_as_non_hooked(tmp_path):
    wl = {POOL_A: _meta(POOL_A), POOL_B: dict(_meta(POOL_B, hooked=True))}
    wl[POOL_B]["hooks"] = ""  # unknown (blank) hooks != hook-risk (same rule as the v4h bucket label)
    assert _eth_source(tmp_path, wl, hooked_fresher=True, eth_price_exclude_hooked=True) == POOL_B


# ===========================================================================
# 3. observability fields
# ===========================================================================
def test_order_fields_and_quotes_attempted_by_type_sync(tmp_path, quote_calls):
    p, w = _make(tmp_path, HOOKED_WL, client=_WaitClient(), observability_s8=True)
    orders = _fire(p, 100)
    w.close()
    assert len(orders) == 1
    raw = json.loads(_lines(tmp_path / "o.jsonl")[0])
    # cheap = POOL_A (non-hooked), expensive = POOL_B (hooked) for this reserve setup
    cheap, exp = raw["pool_cheap"], raw["pool_expensive"]
    assert raw["is_hooked_cheap"] is (cheap == POOL_B) and raw["is_hooked_expensive"] is (exp == POOL_B)
    assert raw["is_hooked_cheap"] != raw["is_hooked_expensive"]
    assert raw["rate_limit_wait_ms"] == 12.5
    s = p.stats_summary()
    assert s["stats"]["quotes_attempted_by_type"] == {"v2/v4h": 1}
    assert s["stats"]["quotes_below_min_net_profit"] == 0
    assert s["min_net_profit_usd"] == -1e18  # observability on -> registered even at a non-positive value
    p.close()


def test_rate_limit_wait_is_null_when_unmeasurable(tmp_path, quote_calls):
    p, w = _make(tmp_path, HOOKED_WL, client=_Client(), observability_s8=True)  # client without limiter hooks
    _fire(p, 100)
    w.close()
    raw = json.loads(_lines(tmp_path / "o.jsonl")[0])
    assert "rate_limit_wait_ms" in raw and raw["rate_limit_wait_ms"] is None
    assert raw["is_hooked_cheap"] in (True, False)
    p.close()


def test_async_worker_reports_wait_and_counts_by_type(tmp_path, quote_calls):
    p, w = _make(tmp_path, HOOKED_WL, client=_WaitClient(), observability_s8=True,
                 async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=16)
    _fire(p, 100)
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and p.stats.shadow_orders_written < 1:
        p.pump_quote_results()
        time.sleep(0.01)
    p.shutdown_quote_workers()
    w.close()
    raw = json.loads(_lines(tmp_path / "o.jsonl")[0])
    assert raw["rate_limit_wait_ms"] == 12.5  # measured on the WORKER thread, carried back to the caller thread
    assert p.stats.quotes_attempted_by_type == {"v2/v4h": 1}
    p.close()


def test_observability_implied_by_skip_hooked(tmp_path, quote_calls):
    wl = {POOL_A: _meta(POOL_A), POOL_B: _meta(POOL_B)}
    p, w = _make(tmp_path, wl, skip_hooked_signals=True)
    _fire(p, 100)
    w.close()
    raw = json.loads(_lines(tmp_path / "o.jsonl")[0])
    assert raw["is_hooked_cheap"] is False and raw["is_hooked_expensive"] is False
    assert "quotes_attempted_by_type" in p.stats_summary()["stats"]
    p.close()


def test_rpc_rate_limiter_thread_wait_and_client_hooks():
    t = [0.0]
    lim = RpcRateLimiter(max_rps=10.0, burst=1, time_fn=lambda: t[0], sleep_fn=lambda s: t.__setitem__(0, t[0] + s))
    lim.reset_thread_wait()
    assert lim.acquire() and lim.thread_wait_ms() == 0.0  # first token is free (burst)
    assert lim.acquire() and lim.thread_wait_ms() > 0.0  # second one queues behind the bucket
    waited = lim.thread_wait_ms()
    assert lim.acquire() and lim.thread_wait_ms() > waited  # accumulates
    lim.reset_thread_wait()
    assert lim.thread_wait_ms() == 0.0

    # other threads' waits are not mixed in
    seen = []
    th = threading.Thread(target=lambda: seen.append(lim.thread_wait_ms()))
    th.start()
    th.join()
    assert seen == [0.0]

    cfg = ProviderConfig(http_url="http://127.0.0.1:9/x")
    assert JsonRpcHttpClient(cfg).thread_rate_limit_wait_ms() is None  # no limiter -> unknowable
    c = JsonRpcHttpClient(cfg, rate_limiter=lim)
    c.reset_thread_rate_limit_wait()
    assert c.thread_rate_limit_wait_ms() == 0.0


# ===========================================================================
# 4a. min_net_profit_usd: pipeline side
# ===========================================================================
def test_min_net_profit_below_threshold_writes_no_order_and_is_counted(tmp_path, monkeypatch):
    # gross 0.01 USDG-quote-units-equivalent -> est_net far below 1.0
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: _ok_quote(gross=10**6))
    wl = {POOL_A: _meta(POOL_A), POOL_B: _meta(POOL_B)}
    p, w = _make(tmp_path, wl, min_net_profit_usd=1000.0, observability_s8=True)
    assert _fire(p, 100) == []
    w.close()
    assert p.stats.quotes_ok == 1 and p.stats.shadow_orders_written == 0
    s = p.stats_summary()
    assert s["stats"]["quotes_below_min_net_profit"] == 1
    assert s["min_net_profit_usd"] == 1000.0
    p.close()


def test_min_net_profit_registered_when_positive_even_without_s8_flags(tmp_path, quote_calls):
    wl = {POOL_A: _meta(POOL_A), POOL_B: _meta(POOL_B)}
    p, w = _make(tmp_path, wl, min_net_profit_usd=0.03)
    s = p.stats_summary()
    assert s["min_net_profit_usd"] == 0.03
    assert "quotes_attempted_by_type" not in s["stats"]  # the other S8 fields stay off
    w.close()
    p.close()


def test_min_net_profit_in_local_prescreen_config_audit_mode(tmp_path, quote_calls):
    wl = {POOL_A: _meta(POOL_A), POOL_B: _meta(POOL_B)}
    p, w = _make(tmp_path, wl, min_net_profit_usd=0.03, local_prescreen="audit",
                 local_audit_path=tmp_path / "audit.jsonl")
    s = p.stats_summary()
    assert s["local_prescreen"]["config"]["min_net_profit_usd"] == 0.03
    assert s["min_net_profit_usd"] == 0.03
    w.close()
    p.close()


def test_runner_parser_s8_defaults_and_flags():
    from tools.shadow.runner import build_parser
    base = ["--registry-file", "a", "--liquidity-state-file", "b", "--out", "c", "--max-runtime-seconds", "1",
            "--cu-budget", "1"]
    a = build_parser().parse_args(base)
    assert (a.skip_hooked_signals, a.eth_price_exclude_hooked, a.s8_observability) == (False, False, False)
    assert a.min_net_profit_usd == 0.0
    b = build_parser().parse_args(base + ["--skip-hooked-signals", "--eth-price-exclude-hooked", "--s8-observability",
                                          "--min-net-profit-usd", "0.03"])
    assert (b.skip_hooked_signals, b.eth_price_exclude_hooked, b.s8_observability) == (True, True, True)
    assert b.min_net_profit_usd == 0.03


# ===========================================================================
# 4b. offline reports: threshold resolution, population, mismatch alarm
# ===========================================================================
from tools.shadow.sensitivity import (  # noqa: E402
    filter_run_data_by_min_net, resolve_min_net_profit, run_summary_min_net_profit, run_sensitivity,
)


def test_resolve_min_net_profit_precedence_and_notes():
    rs = {"min_net_profit_usd": 0.03}
    r = resolve_min_net_profit(rs, None)
    assert (r["threshold_usd"], r["source"], r["mismatch"], r["warning"]) == (0.03, "run_summary", False, None)
    assert "事先登记" in r["note"] and "$0.03" in r["note"]
    r = resolve_min_net_profit(rs, 0.03)  # explicit but equal: still registered
    assert r["source"] == "cli" and not r["mismatch"] and "事先登记" in r["note"]
    r = resolve_min_net_profit(rs, 0.0)  # explicit wins, mismatch alarms
    assert r["threshold_usd"] == 0.0 and r["mismatch"] and "MISMATCH" in r["warning"]
    r = resolve_min_net_profit({"stats": {}}, 0.03)  # old run, CLI value = post-hoc counterfactual
    assert r["threshold_usd"] == 0.03 and not r["mismatch"] and "事后" in r["note"]
    r = resolve_min_net_profit({"stats": {}}, None)
    assert r["threshold_usd"] is None and r["source"] == "none"
    # local_prescreen.config is the fallback location
    assert run_summary_min_net_profit({"local_prescreen": {"config": {"min_net_profit_usd": 0.05}}}) == 0.05
    assert run_summary_min_net_profit(None) is None


def test_filter_run_data_by_min_net():
    orders = [{"est_net_profit_usd": v} for v in (0.01, 0.03, 0.5, None)]
    rd = {"orders": orders, "joined": [(o, None) for o in orders], "unmatched_orders": 4}
    assert filter_run_data_by_min_net(rd, None) is rd
    out = filter_run_data_by_min_net(rd, 0.03)
    assert [o["est_net_profit_usd"] for o in out["orders"]] == [0.03, 0.5]  # >= threshold; None counts as 0.0
    assert out["min_net_profit_filter"]["orders_excluded_below_threshold"] == 2
    assert len(rd["orders"]) == 4  # input untouched


def _session(tmp_path: Path, name: str, n: int, small: int, registered: Any = "absent") -> Path:
    """n independent always-WIN valid samples; the first `small` of them have est_net 0.01 (below 0.03)."""
    from tools.test_shadow_gate_check import _go_case_closing, _go_case_order, _write_session_dir
    d = tmp_path / name
    orders = []
    for i in range(n):
        o = _go_case_order(i)
        o["est_net_profit_usd"] = 0.01 if i < small else 10.0
        orders.append(o)
    arrivals = [{"block_number": 2000 + i, "source": "block_clock", "arrival_utc": i + 1.5} for i in range(n)]
    _write_session_dir(d, orders, [_go_case_closing(i) for i in range(n)], arrivals)
    if registered != "absent":
        (d / "run_summary.json").write_text(json.dumps({"stats": {}, "min_net_profit_usd": registered}), encoding="utf-8")
    return d


def test_gate_check_population_under_registered_threshold(tmp_path):
    from tools.shadow.gate_check import build_gate_report, build_session_report, render_markdown
    d = _session(tmp_path, "s", n=40, small=10, registered=0.03)
    r = build_session_report(d)  # threshold comes from run_summary
    mnp = r["min_net_profit"]
    assert (mnp["threshold_usd"], mnp["source"], mnp["orders_before"], mnp["orders_after"]) == (0.03, "run_summary", 40, 30)
    assert r["gate2_strict_inputs"]["total_clusters"] == 30 and r["gate2_strict_inputs"]["win_cluster_count"] == 30
    assert r["daily_report"]["orders"]["total_orders_level0"] == 30  # valid-sample ratio population follows too
    assert r["daily_report"]["min_net_profit"]["threshold_usd"] == 0.03
    rep = build_gate_report([d])
    assert rep["min_net_profit_warnings"] == [] and rep["min_net_profit_usd_by_session"][str(d)] == 0.03
    md = render_markdown(rep)
    assert "事先登记" in md and "40 单 -> 30 单" in md


def test_gate_check_cli_override_wins_and_mismatch_alarms(tmp_path):
    from tools.shadow.gate_check import build_gate_report, build_session_report
    d = _session(tmp_path, "s", n=40, small=10, registered=0.03)
    r = build_session_report(d, min_net_profit_usd=0.0)
    assert r["min_net_profit"]["mismatch"] and r["gate2_strict_inputs"]["total_clusters"] == 40
    rep = build_gate_report([d], min_net_profit_usd=0.0)
    assert len(rep["min_net_profit_warnings"]) == 1 and "MISMATCH" in rep["min_net_profit_warnings"][0]


def test_gate_check_legacy_run_without_registration_is_unfiltered(tmp_path):
    from tools.shadow.gate_check import build_session_report
    d = _session(tmp_path, "s", n=40, small=10)  # run_summary has no min_net_profit_usd
    r = build_session_report(d)
    assert r["min_net_profit"]["threshold_usd"] is None
    assert r["gate2_strict_inputs"]["total_clusters"] == 40
    r = build_session_report(d, min_net_profit_usd=0.03)  # explicit counterfactual on an unregistered run
    assert r["gate2_strict_inputs"]["total_clusters"] == 30 and "事后" in r["min_net_profit"]["note"]


def test_gate_check_warns_when_sessions_use_different_thresholds(tmp_path):
    from tools.shadow.gate_check import build_gate_report
    a = _session(tmp_path, "a", n=32, small=0, registered=0.03)
    b = _session(tmp_path, "b", n=32, small=0, registered=0.05)
    rep = build_gate_report([a, b])
    assert any("DIFFERENT" in w for w in rep["min_net_profit_warnings"])


def test_daily_report_and_sensitivity_default_to_run_summary_threshold(tmp_path):
    from tools.shadow.daily_report import build_report, render_markdown
    d = _session(tmp_path, "s", n=40, small=10, registered=0.03)
    rep = build_report(d)
    assert rep["orders"]["total_orders"] == 30 and rep["min_net_profit"]["orders_excluded_below_threshold"] == 10
    assert "阈值 $0.03 为事先登记" in render_markdown(rep)
    rep0 = build_report(d, min_net_profit_usd=0.0)
    assert rep0["orders"]["total_orders"] == 40 and rep0["min_net_profit"]["mismatch"]
    srep, rd = run_sensitivity(d)
    assert srep["orders_loaded"] == 30 and srep["min_net_profit"]["threshold_usd"] == 0.03
    srep, rd = run_sensitivity(d, min_net_profit_usd=0.0)
    assert srep["orders_loaded"] == 40 and srep["min_net_profit"]["mismatch"]


def test_analyze_local_audit_reads_threshold_from_run_summary(tmp_path, capsys):
    from tools.shadow import analyze_local_audit as ala
    audit = tmp_path / "local_audit.jsonl"
    audit.write_text("", encoding="utf-8")
    (tmp_path / "run_summary.json").write_text(
        json.dumps({"min_net_profit_usd": 0.03, "local_prescreen": {"config": {"min_net_profit_usd": 0.03}}}),
        encoding="utf-8")
    out = tmp_path / "r.json"
    argv = sys.argv
    try:
        sys.argv = ["analyze_local_audit.py", str(audit), "--out-json", str(out)]
        assert ala.main() == 0
        rep = json.loads(out.read_text(encoding="utf-8"))
        assert rep["min_net_profit_usd"] == 0.03 and "事先登记" in rep["min_net_profit_registration"]["note"]
        sys.argv = ["analyze_local_audit.py", str(audit), "--out-json", str(out), "--min-net-profit-usd", "0.10"]
        assert ala.main() == 0
        rep = json.loads(out.read_text(encoding="utf-8"))
        assert rep["min_net_profit_usd"] == 0.10 and rep["min_net_profit_registration"]["mismatch"]
        assert "MISMATCH" in capsys.readouterr().err
    finally:
        sys.argv = argv
