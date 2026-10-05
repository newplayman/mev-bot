#!/usr/bin/env python3
"""
tools/test_local_prescreen_audit.py -- R20-LPAUDIT tests (review-fix round).

Groups:
  1. off mode vs the pre-change baseline (snapshot generated from 2e79a92), runner-level
     topics / parser defaults, audit mode leaves orders + RPC path untouched;
  2. audit rows: two directions, dir=2 pairing, no fallback, async path, enqueue-only
     estimation, rate limit, CPU stats, net-profit parity with the on-chain formula;
  3. background bootstrap: thread, pinned block, RU, failure / timeout / cap / cooldown /
     cu_budget / refresh / workers / windows-written-on-caller-thread;
  4. LocalStateStore gating: V4 key, liquidity boundaries, same-block ordering, unpinned;
  5. model_family mapping; local mode keeps its legacy sync bootstrap;
  6. LocalAuditWriter failure visibility;
  7. analyze_local_audit.py.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock  # noqa: F401

import pytest

import tools.shadow.pipeline as pm
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.amm_state import PoolState
from tools.shadow.analyze_local_audit import (
    compute_percentiles,
    compute_wilson_lower_bound,
    local_decision,
    local_margin_usd,
    parse_audit_file,
    render_markdown_report,
)
from tools.shadow.detect import MispriceSignal
from tools.shadow.local_audit import LocalAuditWriter
from tools.shadow.local_quote import (
    local_prescreen_estimate,
    local_quote_two_leg,
    model_family,
    _quote_one_leg,
)
from tools.shadow.local_state import (
    SEL_EXTSLOAD,
    SEL_LIQUIDITY,
    SEL_SLOT0,
    SEL_TICK_BITMAP,
    SEL_TICK_SPACING,
    V3_MINT_TOPIC,
    V4_MODIFY_LIQUIDITY_TOPIC,
    LocalStateStore,
    LocalTickWindow,
    canonical_pool_key,
)
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.quote import DEFAULT_MEDIAN_GAS_USED, QuoteResult
from tools.shadow.runner import (
    LOCALQUOTE_EXTRA_TOPICS_V2V3,
    LOCALQUOTE_EXTRA_TOPICS_V4,
    SUBSCRIBE_TOPICS_V2V3,
    SUBSCRIBE_TOPICS_V4,
    build_parser,
    compute_subscription_topics,
)
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, read_shadow_orders
from tools.shadow.sizing import compute_net_profit_usd, quote_units_to_usd

ROOT = Path(__file__).resolve().parent.parent
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "lpaudit_off_baseline_2e79a92"

POOL_A = "0x" + "aa" * 20
POOL_B = "0x" + "bb" * 20
POOL_V3 = "0x" + "cc" * 20
POOL_V3B = "0x" + "dd" * 20
POOL_V3C = "0x" + "ee" * 20
V4_ID = "0x" + "d4" * 32
TOK0 = WETH_ADDR
TOK1 = USDG_ADDR
FEE_TABLE = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str = "0xa") -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data, "blockNumber": hex(block_number),
            "transactionHash": tx_hash, "logIndex": "0x0", "blockHash": "0x" + "ab" * 32}


def _i256(v: int) -> bytes:
    return (v if v >= 0 else (1 << 256) + v).to_bytes(32, "big")


def _mint_log(pool: str, block_number: int, tick_lower: int, tick_upper: int, amount: int, log_index: int = 1) -> dict:
    sender = bytes.fromhex("11" * 20).rjust(32, b"\x00")
    owner = bytes.fromhex("22" * 20).rjust(32, b"\x00")
    return {
        "address": pool,
        "topics": [V3_MINT_TOPIC, "0x" + sender.hex(), "0x" + _i256(tick_lower).hex(), "0x" + _i256(tick_upper).hex()],
        "data": "0x" + owner.hex() + amount.to_bytes(32, "big").hex() + bytes(32).hex() + bytes(32).hex(),
        "blockNumber": hex(block_number), "transactionHash": "0x" + "ff" * 32, "logIndex": hex(log_index),
    }


def _modify_log(pool_id: str, block_number: int, tick_lower: int, tick_upper: int, delta: int, log_index: int = 1) -> dict:
    return {
        "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
        "topics": [V4_MODIFY_LIQUIDITY_TOPIC, pool_id, "0x" + bytes(32).hex()],
        "data": "0x" + _i256(tick_lower).hex() + _i256(tick_upper).hex() + _i256(delta).hex() + bytes(32).hex(),
        "blockNumber": hex(block_number), "transactionHash": "0x" + "ee" * 32, "logIndex": hex(log_index),
    }


def _w(v: int) -> str:
    return v.to_bytes(32, "big").hex()


def _word(v: int) -> str:
    return "0x" + _w(v)


class FakeChain:
    """Fake JSON-RPC client answering the bootstrap eth_calls (tickSpacing / slot0 /
    liquidity / tickBitmap / extsload) with a window that has NO initialized ticks
    (V3: 1 + 1 + 1 + 17 = 20 requests; V4: 1 + 1 + 17 = 19)."""

    def __init__(self, fail: bool = False, raise_at: Optional[int] = None, gate: Optional[threading.Event] = None):
        self.fail, self.raise_at, self.gate = fail, raise_at, gate
        self.calls: List[Dict[str, Any]] = []
        self.lock = threading.Lock()
        self.extsload_n = 0
        self.entered = threading.Event()

    def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
        with self.lock:
            self.calls.append({"method": method, "ref": params[1], "thread": threading.get_ident(),
                               "sel": params[0]["data"][:10]})
            n = len(self.calls)
        self.entered.set()
        if self.raise_at is not None and n == self.raise_at:
            raise TimeoutError("simulated timeout")
        if self.fail:
            return {"ok": False, "error": "boom"}
        if self.gate is not None:
            self.gate.wait(10)
        sel = params[0]["data"][:10]
        if method != "eth_call":
            return {"ok": True, "result": "0x0"}
        if sel == SEL_TICK_SPACING:
            return {"ok": True, "result": _word(10)}
        if sel == SEL_SLOT0:
            return {"ok": True, "result": "0x" + _w(2**96) + _w(0) + "00" * 32 * 5}
        if sel == SEL_LIQUIDITY:
            return {"ok": True, "result": _word(10**18)}
        if sel == SEL_TICK_BITMAP:
            return {"ok": True, "result": _word(0)}
        if sel == SEL_EXTSLOAD:
            with self.lock:
                i = self.extsload_n
                self.extsload_n += 1
            if i == 0:  # slot0: sqrtPriceX96 | tick(0) << 160
                return {"ok": True, "result": _word(2**96)}
            if i == 1:
                return {"ok": True, "result": _word(10**18)}
            return {"ok": True, "result": _word(0)}
        return {"ok": True, "result": _word(0)}


def _v2_meta(pool: str) -> Dict[str, Any]:
    return {"pool": pool, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1",
            "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}


def _v3_meta(pool: str) -> Dict[str, Any]:
    return {"pool": pool, "token0": TOK0, "token1": TOK1, "fee": 500, "is_v3": True, "is_v4": False,
            "usd_volume": 1_000_000.0}


def _v4_meta(pool_id: str) -> Dict[str, Any]:
    return {"pool": pool_id, "token0": TOK0, "token1": TOK1, "fee": 500, "tickSpacing": 10,
            "hooks": "0x" + "00" * 20, "is_v3": False, "is_v4": True, "usd_volume": 1_000_000.0}


def _make_pipeline(tmp_path: Path, watchlist=None, client=None, prescreen="audit", **cfg) -> SignalPipeline:
    kw: Dict[str, Any] = dict(
        eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="t",
        quote_mode="rpc", local_prescreen=prescreen, v2_fee_table=FEE_TABLE, min_net_profit_usd=-1e18,
        local_audit_path=(tmp_path / "local_audit.jsonl") if prescreen == "audit" else None,
    )
    kw.update(cfg)
    watchlist = watchlist or {POOL_A: _v2_meta(POOL_A), POOL_B: _v2_meta(POOL_B)}
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    return SignalPipeline(watchlist=watchlist, client=client or FakeChain(), writer=writer, config=PipelineConfig(**kw))


def _fire(p: SignalPipeline, block: int, reserve1_b: int = 21_000_000) -> list:
    p.handle_log(_sync_log(POOL_A, block, 10_000 * 10**18, 20_000_000 * 10**6, "0xa"), 1)
    return p.handle_log(_sync_log(POOL_B, block, 10_000 * 10**18, reserve1_b * 10**6, "0xb"), 2)


def _fake_quote(direction: int = 1, size: int = 100 * 10**6, gross: int = 5 * 10**6) -> QuoteResult:
    return QuoteResult(
        ok=True, reason="OK", direction=direction, size_quote_units=size, leg1_out=50 * 10**18,
        leg2_out=size + gross, gross_profit_quote_units=gross, tok_quote=TOK1, tok_quote_decimals=6, tok_base=TOK0,
    )


def _wait(cond, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def _rows(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _close(p: SignalPipeline) -> None:
    p.shutdown_quote_workers()
    p.writer.close()
    p.close()


def _signal(cheap: str = POOL_A, exp: str = POOL_B, block: int = 100) -> MispriceSignal:
    return MispriceSignal(
        pool_cheap=cheap, pool_expensive=exp, pair=(TOK0, TOK1), price_cheap=2000.0, price_expensive=2100.0,
        gap_bps=500.0, hurdle_bps=60.0, excess_bps=440.0, fee_cheap_bps=30.0, fee_expensive_bps=30.0,
        usd_volume_cheap=1e6, usd_volume_expensive=1e6, block_number=block, detected_local_monotonic_ns=1000,
    )


def _v2_state(pool: str, r0: int, r1: int, block: int = 100) -> PoolState:
    return PoolState(
        pool=pool, venue="v2", pair=(TOK0, TOK1), price=r1 / 1e6 / (r0 / 1e18), block_number=block,
        tx_hash="0x" + "11" * 32, log_index=0, updated_local_monotonic_ns=1000, updated_wall_utc=time.time(),
        reserve0=r0, reserve1=r1,
    )


def _v3_state(pool: str, block: int, tick: int = 100, liquidity: int = 1_000_000, log_index: int = 0) -> PoolState:
    return PoolState(
        pool=pool, venue="v3", pair=(TOK0, TOK1), price=2000.0, block_number=block, tx_hash="0x" + "11" * 32,
        log_index=log_index, updated_local_monotonic_ns=1000, updated_wall_utc=time.time(),
        sqrt_price_x96=2**96, liquidity=liquidity, tick=tick,
    )


def _pinned_window(pinned: int = 500, tick: int = 100, liquidity: int = 1_000_000) -> LocalTickWindow:
    return LocalTickWindow(
        fee_pips=500, tick_spacing=10, initialized=True, tick=tick, sqrt_price_x96=2**96, liquidity=liquidity,
        ticks={}, last_refresh_block=pinned, pinned_block=pinned, last_refresh_monotonic_ns=time.monotonic_ns(),
    )


V2_RES = (10_000 * 10**18, 20_000_000 * 10**6, 10_000 * 10**18, 21_000_000 * 10**6)


def _v2_estimate_inputs(reversed_roles: bool = False):
    a, b = POOL_A, POOL_B
    states = {a: _v2_state(a, V2_RES[0], V2_RES[1]), b: _v2_state(b, V2_RES[2], V2_RES[3])}
    sig = _signal(cheap=b if reversed_roles else a, exp=a if reversed_roles else b)
    return sig, _v2_meta(sig.pool_cheap), _v2_meta(sig.pool_expensive), states


# ===========================================================================
# 1. off mode vs pre-change baseline; runner-level; audit leaves RPC path alone
# ===========================================================================
def _load_scenario():
    import importlib.util
    spec = importlib.util.spec_from_file_location("lpaudit_off_scenario", FIXTURE_DIR / "scenario.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _json_roundtrip(o):
    return json.loads(json.dumps(o, default=str))


def test_off_mode_matches_pre_change_baseline_snapshot(tmp_path):
    """snapshot.json = tests/fixtures/lpaudit_off_baseline_2e79a92/scenario.py run against
    `git archive 2e79a92`. With --local-prescreen off (default) EVERYTHING must match: each
    order, the ENTIRE PipelineStats, quote_signal call list, raw RPC count, the set of summary
    keys (no local_prescreen block), no state store, no bootstrap/audit threads, and the
    runner's subscription topic lists for --quote-mode rpc / local."""
    snap = json.loads((FIXTURE_DIR / "snapshot.json").read_text(encoding="utf-8"))
    got = _json_roundtrip(_load_scenario().run(tmp_path))
    for section in ("sync", "async_fifo"):
        assert len(got[section]["orders"]) == len(snap[section]["orders"]) >= 1
        assert got[section] == snap[section], section
        assert got[section]["has_local_state_store"] is False
        assert got[section]["extra_thread_names"] == []
        assert "local_prescreen" not in got[section]["summary_keys"]
        assert got[section]["raw_rpc_calls"] == 0
    rpc = compute_subscription_topics("rpc", "off")
    assert rpc == (snap["subscription_topics"]["rpc"]["v2v3"], snap["subscription_topics"]["rpc"]["v4"], 0)
    loc = compute_subscription_topics("local", "off")
    assert loc == (snap["subscription_topics"]["local"]["v2v3"], snap["subscription_topics"]["local"]["v4"],
                   snap["subscription_topics"]["local"]["extra"])
    assert compute_subscription_topics("local+verify", "off") == loc


def test_off_pipeline_has_no_prescreen_machinery(tmp_path):
    p = _make_pipeline(tmp_path, prescreen="off")
    assert p.local_state_store is None and p._bootstrap_queue is None and p._bootstrap_workers == []
    assert p._local_audit_writer is None and not (tmp_path / "local_audit.jsonl").exists()
    assert "local_prescreen" not in p.stats_summary()
    assert not any(t.name.startswith("shadow-bootstrap") or t.name == "shadow-local-audit-writer"
                   for t in threading.enumerate())
    p.writer.close()
    p.close()


def test_extra_subscriptions_only_for_audit_or_local():
    assert compute_subscription_topics("rpc", "off") == (SUBSCRIBE_TOPICS_V2V3, SUBSCRIBE_TOPICS_V4, 0)
    n = len(LOCALQUOTE_EXTRA_TOPICS_V2V3) + len(LOCALQUOTE_EXTRA_TOPICS_V4)
    assert n == 3
    for qm, lp in (("rpc", "audit"), ("local", "off"), ("local+verify", "off"), ("local", "audit")):
        v2v3, v4, extra = compute_subscription_topics(qm, lp)
        assert extra == n
        assert v2v3 == SUBSCRIBE_TOPICS_V2V3 + LOCALQUOTE_EXTRA_TOPICS_V2V3
        assert v4 == SUBSCRIBE_TOPICS_V4 + LOCALQUOTE_EXTRA_TOPICS_V4
    # the returned lists are copies: mutating them must not leak into the module constants
    v2v3, _v4, _ = compute_subscription_topics("rpc", "audit")
    v2v3.append("x")
    assert "x" not in SUBSCRIBE_TOPICS_V2V3


def test_runner_parser_defaults_and_refresh_semantics():
    a = build_parser().parse_args(["--registry-file", "a", "--liquidity-state-file", "b", "--out", "c",
                                   "--max-runtime-seconds", "1", "--cu-budget", "1"])
    assert a.local_prescreen == "off" and a.quote_mode == "rpc"
    assert a.local_state_refresh_interval_seconds == 300.0  # pre-existing default UNCHANGED
    assert a.local_state_refresh_seconds == 1800.0  # audit-only
    assert (a.local_audit_max_rows, a.local_audit_max_per_sec) == (200000, 200)
    assert (a.local_bootstrap_request_cap, a.local_bootstrap_workers, a.local_bootstrap_cooldown_seconds) == (60000, 2, 60.0)  # R20-LBATCH: 300 -> 60
    assert (a.local_bootstrap_max_pin_age_blocks, a.local_bootstrap_queue_max, a.local_audit_max_cpu_ms_per_sec) == (200, 64, 100.0)  # R20-LBATCH: pin age 80 -> 200
    assert a.local_bootstrap_mode == "batch" and a.local_bootstrap_multicall_max_subcalls == 256


def test_audit_mode_does_not_change_orders_stats_or_rpc_path(tmp_path):
    """audit on the same scenario: orders, the whole PipelineStats, quote_signal calls and the
    raw RPC count equal the off-mode (== pre-change) snapshot; only the extra summary block and
    the writer/bootstrap threads differ."""
    snap = json.loads((FIXTURE_DIR / "snapshot.json").read_text(encoding="utf-8"))
    got = _json_roundtrip(_load_scenario().run(
        tmp_path, extra_cfg=dict(local_prescreen="audit", local_audit_path=tmp_path / "audit.jsonl",
                                 v2_fee_table=FEE_TABLE)))
    for section in ("sync", "async_fifo"):
        for key in ("orders", "stats", "quote_signal_calls", "raw_rpc_calls", "dropped_signals"):
            assert got[section][key] == snap[section][key], (section, key)
        assert "local_prescreen" in got[section]["summary_keys"]
        assert got[section]["has_local_state_store"] is True
        assert any("bootstrap" in n for n in got[section]["extra_thread_names"])


# ===========================================================================
# 2. audit rows
# ===========================================================================
def test_audit_row_sync_path_two_directions_and_same_point_delta(tmp_path, monkeypatch):
    p = _make_pipeline(tmp_path)
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: _fake_quote(direction=1))
    orders = _fire(p, 100)
    assert len(orders) == 1 and orders[0].quote_mode == "rpc"
    sts = p.store.states
    _close(p)
    rows = _rows(tmp_path / "local_audit.jsonl")
    assert len(rows) == 1
    r = rows[0]
    assert r["local_ok"] and r["local_dir1_size"] and r["local_dir2_size"]  # both directions estimated
    assert r["onchain_ok"] and r["onchain_direction"] == 1 and r["onchain_size"] == 100 * 10**6
    assert r["size_usd"] == pytest.approx(r["local_best_size_usd"]) and r["onchain_size_usd"] == pytest.approx(100.0)
    for k in ("window_last_refresh_block_cheap", "window_age_s_cheap", "window_pinned_cheap"):
        assert k in r and r[k] is None  # V2 legs have no window
    # same (dir, size) point, independent recomputation
    q, _ = local_quote_two_leg(
        tok_quote=TOK1, tok_base=TOK0, amount_in=100 * 10**6, pool_meta_cheap=_v2_meta(r["pool_cheap"]),
        pool_meta_expensive=_v2_meta(r["pool_expensive"]), state_cheap=sts[r["pool_cheap"]],
        state_expensive=sts[r["pool_expensive"]], local_windows={}, v2_fee_table=FEE_TABLE,
        tok_quote_decimals=6, direction=1)
    assert r["local_at_onchain_point_reason"] == "OK" and r["local_at_onchain_gross"] == q.gross_profit_quote_units
    assert r["local_at_onchain_leg1_out"] == q.leg1_out and r["local_at_onchain_leg2_out"] == q.leg2_out
    assert r["delta_gross_usd"] == pytest.approx(abs(5.0 - q.gross_profit_quote_units / 1e6))
    assert r["delta_gross_bps"] == pytest.approx(r["delta_gross_usd"] / 100.0 * 1e4)
    assert r["onchain_net_usd"] is not None and r["onchain_net_reason"] == "OK"


def test_audit_row_no_fallback_when_onchain_point_not_local(tmp_path, monkeypatch):
    """The on-chain (dir, size) point is not a local grid point -> reason recorded, delta EMPTY.
    It must not fall back to the local best size / direction gross."""
    p = _make_pipeline(tmp_path)
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: _fake_quote(direction=1, size=12_345_678))
    _fire(p, 100)
    _close(p)
    r = _rows(tmp_path / "local_audit.jsonl")[0]
    assert r["local_ok"] is True and r["local_best_size"] is not None and r["local_dir1_gross"] is not None
    assert r["local_at_onchain_point_ok"] is False
    assert r["local_at_onchain_point_reason"] == "ONCHAIN_POINT_NOT_IN_LOCAL_GRID"
    assert r["local_at_onchain_gross"] is None
    assert r["delta_gross_usd"] is None and r["delta_gross_bps"] is None


def test_audit_row_onchain_failure_and_local_not_ok_reasons(tmp_path, monkeypatch):
    p = _make_pipeline(tmp_path, v2_fee_table={})  # unverified V2 fee -> local untrusted
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: _fake_quote())
    # fee table empty: fee_bps_for needs the registry fee; signals still judged with meta fee=30
    _fire(p, 100)
    _close(p)
    rows = _rows(tmp_path / "local_audit.jsonl")
    assert rows and rows[0]["local_ok"] is False and "UNVERIFIED_V2_FEE" in rows[0]["local_reason"]
    assert rows[0]["local_at_onchain_point_reason"] == "LOCAL_NOT_OK"
    assert rows[0]["delta_gross_usd"] is None


def test_direction2_estimate_pairs_with_onchain_direction2(tmp_path):
    """A signal whose cheap/expensive labels are reversed (the V2-combo mislabel seen in S1/S2b)
    is only profitable in direction 2. The estimate must see that, and the audit row for an
    on-chain direction=2 quote must compare against the LOCAL direction=2 point."""
    sig, mc, me, states = _v2_estimate_inputs(reversed_roles=True)
    res = local_prescreen_estimate(sig, mc, me, states, {}, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE,
                                   base_fee_wei=10**9)
    assert res.ok and res.dir1_ok and res.dir2_ok
    assert res.dir2_gross > 0 > res.dir1_gross and res.best_dir == 2
    g2 = res.grid_evals[(2, 100 * 10**6)]
    q2, _ = local_quote_two_leg(
        tok_quote=TOK1, tok_base=TOK0, amount_in=100 * 10**6, pool_meta_cheap=mc, pool_meta_expensive=me,
        state_cheap=states[sig.pool_cheap], state_expensive=states[sig.pool_expensive], local_windows={},
        v2_fee_table=FEE_TABLE, tok_quote_decimals=6, direction=2)
    assert g2[0] == q2.gross_profit_quote_units and g2[1] == q2.leg1_out and g2[2] == q2.leg2_out
    assert g2[0] != res.grid_evals[(1, 100 * 10**6)][0]

    p = _make_pipeline(tmp_path)
    p.store.states.update(states)
    p._write_local_audit_row(signal=sig, meta_cheap=mc, meta_expensive=me, record_extra={},
                             local_prescreen_data=res.to_dict(),
                             quote=_fake_quote(direction=2, size=100 * 10**6, gross=g2[0]))
    p.writer.close()
    p.close()
    r = _rows(tmp_path / "local_audit.jsonl")[0]
    assert r["onchain_direction"] == 2 and r["local_at_onchain_point_reason"] == "OK"
    assert r["local_at_onchain_gross"] == g2[0] and r["delta_gross_usd"] == pytest.approx(0.0)
    assert r["local_best_dir"] == 2


def test_audit_row_in_async_quoting_path(tmp_path, monkeypatch):
    p = _make_pipeline(tmp_path, async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=16,
                       max_quote_lag_blocks=1000)
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: _fake_quote(direction=1))
    _fire(p, 100)
    assert _wait(lambda: (p.pump_quote_results(), p.stats.quotes_ok >= 1)[1])
    _close(p)
    rows = _rows(tmp_path / "local_audit.jsonl")
    assert len(rows) == 1 and rows[0]["onchain_ok"] and rows[0]["local_ok"]
    assert rows[0]["local_at_onchain_point_reason"] == "OK" and rows[0]["delta_gross_usd"] is not None
    assert p.prescreen_stats.estimates_done == 1 and p.prescreen_stats.rows_enqueued == 1


def _count_enqueues(p: SignalPipeline, priority: bool) -> List[int]:
    """Counts really-accepted queue hand-offs (fifo put_nowait success / priority offer -> queued)."""
    ok: List[int] = []
    q = p._quote_queue
    if priority:
        orig_offer = q.offer

        def offer(*a, **k):
            queued, victims = orig_offer(*a, **k)
            if queued:
                ok.append(1)
            return queued, victims

        q.offer = offer
    else:
        orig_put = q.put_nowait

        def put_nowait(job):
            orig_put(job)  # raises queue.Full when full
            ok.append(1)

        q.put_nowait = put_nowait
    return ok


@pytest.mark.parametrize("scheduler", ["fifo", "priority"])
def test_estimate_only_for_really_enqueued_signals(tmp_path, monkeypatch, scheduler):
    """Estimate runs AFTER the stale gate and the queue_full/coalesce decision: never for a
    stale-gated signal, never for a signal the queue rejected."""
    started, release = threading.Event(), threading.Event()

    def slow_quote(**kw):
        started.set()
        release.wait(10)
        return _fake_quote()

    monkeypatch.setattr(pm, "quote_signal", slow_quote)
    p = _make_pipeline(tmp_path, async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=1,
                       max_quote_lag_blocks=3, quote_scheduler=scheduler)
    enq = _count_enqueues(p, priority=(scheduler == "priority"))
    calls: List[int] = []
    orig = p._prescreen_estimate
    p._prescreen_estimate = lambda *a, **k: (calls.append(1), orig(*a, **k))[1]
    _fire(p, 100)  # taken by the (blocked) worker
    assert started.wait(5)
    for b in range(101, 106):  # 2 signals per fire: the queue (maxsize 1) rejects most of them
        _fire(p, b, reserve1_b=21_000_000 - 1000 * (b - 100))
    assert p.stats.signals_dropped_queue_full >= 1
    assert len(calls) == len(enq) >= 1
    n = len(calls)
    p.on_new_head(1000, 0)  # head far ahead -> stale at the gate
    _fire(p, 106)
    assert p.stats.signals_dropped_stale >= 1 and len(calls) == n
    release.set()
    _close(p)


def test_rate_limit_skips_excess_and_counts(tmp_path, monkeypatch):
    p = _make_pipeline(tmp_path, local_audit_max_per_sec=2)
    p._audit_clock = lambda: 1000.4  # one fixed wall-clock second
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: _fake_quote())
    for b in range(100, 105):
        _fire(p, b)
    ps = p.prescreen_stats
    total = p.stats.quotes_attempted
    assert total > 2
    assert ps.estimates_done == 2 and ps.estimates_skipped_rate_limit == total - 2
    p._audit_clock = lambda: 1001.2  # next second: budget is back
    done_before = ps.estimates_done
    _fire(p, 105)
    assert ps.estimates_done == done_before + 2
    summ = p.stats_summary()["local_prescreen"]
    assert summ["estimates_skipped_rate_limit"] == ps.estimates_skipped_rate_limit and summ["estimate_cpu_ms_total"] > 0
    assert summ["estimate_cpu_ms_mean"] == pytest.approx(summ["estimate_cpu_ms_total"] / ps.estimates_done)
    n_est = ps.estimates_done
    _close(p)
    rows = _rows(tmp_path / "local_audit.jsonl")
    assert len(rows) == n_est  # skipped signals leave no row; the skip count is in stats
    assert p.prescreen_stats.rows_without_estimate == p.stats.quotes_attempted - n_est


def test_local_net_uses_onchain_formula_inputs():
    """median_gas_used falls back to DEFAULT_MEDIAN_GAS_USED (like the on-chain path) and a
    missing base fee is a recorded reason, never a fabricated 1 gwei."""
    sig, mc, me, states = _v2_estimate_inputs()
    base_fee = 7_000_000_000
    res = local_prescreen_estimate(sig, mc, me, states, {}, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE,
                                   base_fee_wei=base_fee, median_gas_used=None)
    assert res.ok
    q = QuoteResult(ok=True, reason="OK", size_quote_units=res.dir1_size, direction=1,
                    gross_profit_quote_units=res.dir1_gross, tok_quote=TOK1, tok_base=TOK0, tok_quote_decimals=6)
    expect = compute_net_profit_usd(q, 2700.0, base_fee, {}, 0.0, DEFAULT_MEDIAN_GAS_USED)
    assert res.dir1_net_usd == pytest.approx(expect.net_profit_usd)
    assert res.dir1_net_usd != pytest.approx(compute_net_profit_usd(q, 2700.0, base_fee, {}, 0.0, 180000).net_profit_usd)
    res2 = local_prescreen_estimate(sig, mc, me, states, {}, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE,
                                    base_fee_wei=None)
    assert not res2.ok and res2.reason == "MISSING_BASE_FEE"
    res3 = local_prescreen_estimate(sig, mc, me, states, {}, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE,
                                    base_fee_wei=base_fee, median_gas_used=200_000)
    assert res3.dir1_net_usd != pytest.approx(res.dir1_net_usd)


def test_estimate_reason_codes():
    sig, mc, me, states = _v2_estimate_inputs()
    r = local_prescreen_estimate(sig, mc, me, states, {}, eth_price_usd=2700.0, v2_fee_table={}, base_fee_wei=10**9)
    assert not r.ok and "UNVERIFIED_V2_FEE" in r.reason
    hooked = dict(_v4_meta(V4_ID), hooks="0x" + "12" * 20)
    r = local_prescreen_estimate(sig, hooked, me, states, {}, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE,
                                 base_fee_wei=10**9)
    assert not r.ok and r.reason.startswith("V4_HOOKS_NONZERO")
    r = local_prescreen_estimate(sig, _v3_meta(POOL_A), me, states, {}, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE,
                                 base_fee_wei=10**9)
    assert not r.ok and r.reason.startswith("LOCAL_STATE_NOT_INITIALIZED:cheap")
    r = local_prescreen_estimate(sig, mc, me, {}, {}, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE, base_fee_wei=10**9)
    assert r.reason == "MISSING_POOL_STATE"


# ===========================================================================
# 3. background bootstrap
# ===========================================================================
def _v3_pipeline(tmp_path, chain=None, **cfg) -> SignalPipeline:
    wl = {POOL_V3: _v3_meta(POOL_V3), POOL_V3B: _v3_meta(POOL_V3B), POOL_V3C: _v3_meta(POOL_V3C)}
    p = _make_pipeline(tmp_path, watchlist=wl, client=chain or FakeChain(), **cfg)
    p.feed_head = 200
    return p


def _pump_until(p: SignalPipeline, cond, timeout: float = 5.0) -> bool:
    return _wait(lambda: (p.pump_bootstrap_results(), cond())[1], timeout)


def test_bootstrap_off_caller_thread_pinned_block_real_ru_and_caller_thread_writes(tmp_path):
    chain = FakeChain()
    p = _v3_pipeline(tmp_path, chain)
    writers: List[int] = []

    class Spy(dict):
        def __setitem__(self, k, v):
            writers.append(threading.get_ident())
            super().__setitem__(k, v)

    p.local_state_store.windows = Spy()
    assert p._request_window_async(_v3_meta(POOL_V3), 150) == "queued"
    assert POOL_V3 not in p.local_state_store.windows  # nothing installed before the pump
    assert _pump_until(p, lambda: POOL_V3 in p.local_state_store.windows)
    win = p.local_state_store.windows[POOL_V3]
    assert win.initialized and win.pinned_block == 200 and win.last_refresh_block == 200
    assert len(chain.calls) == 20 and win.bootstrap_calls == 20
    assert {c["ref"] for c in chain.calls} == {hex(200)}  # pinned (feed head), never "latest"
    assert all(c["thread"] != threading.get_ident() for c in chain.calls)  # not the caller thread
    assert writers and set(writers) == {threading.get_ident()}  # windows written on the caller thread ONLY
    ps = p.prescreen_stats
    assert ps.bootstrap_requests == 20 and p.stats.cu_used == 26 * 20
    assert p.ru_meter.cumulative_counts["eth_call"] == 20  # the real count, not a flat 20 by luck: see next test
    _close(p)


class TickChain(FakeChain):
    """Like FakeChain but tickBitmap word 0 flags two initialized ticks (raw 10 and 20), so a
    bootstrap costs 20 + 2 requests (two extra ticks() reads)."""

    def call_raw(self, method, params):
        sel = params[0]["data"][:10]
        if method == "eth_call" and sel == SEL_TICK_BITMAP and params[0]["data"].endswith("00" * 32):
            with self.lock:
                self.calls.append({"method": method, "ref": params[1], "thread": threading.get_ident(), "sel": sel})
            return {"ok": True, "result": _word(0b110)}
        if method == "eth_call" and sel == "0xf30dba93":  # ticks(int24)
            with self.lock:
                self.calls.append({"method": method, "ref": params[1], "thread": threading.get_ident(), "sel": sel})
            return {"ok": True, "result": "0x" + _w(5) + _w(7) + "00" * 32 * 6}
        return super().call_raw(method, params)


def test_bootstrap_ru_counts_extra_tick_reads(tmp_path):
    """A window with initialized ticks costs 20 + N; the RU record must be the real 20 + N."""
    chain = TickChain()
    p = _v3_pipeline(tmp_path, chain)
    p._request_window_async(_v3_meta(POOL_V3), 150)
    assert _pump_until(p, lambda: POOL_V3 in p.local_state_store.windows)
    win = p.local_state_store.windows[POOL_V3]
    assert win.initialized and sorted(win.ticks) == [10, 20]
    assert len(chain.calls) == 22 and p.prescreen_stats.bootstrap_requests == 22
    assert p.ru_meter.cumulative_counts["eth_call"] == 22 and p.stats.cu_used == 26 * 22
    _close(p)


def test_local_mode_ru_is_real_request_count_not_flat_20(tmp_path):
    """--quote-mode local: a window with N initialized ticks costs 20 + N requests; cu_used and the RU
    meter must record all of them (was a fixed 2*hw+4 = 20)."""
    chain = TickChain()
    wl = {POOL_V3: _v3_meta(POOL_V3)}
    p = _make_pipeline(tmp_path, watchlist=wl, client=chain, prescreen="off", quote_mode="local")
    p._ensure_local_window(wl[POOL_V3], 150)
    assert len(chain.calls) == 22
    assert p.stats.cu_used == 26 * 22 and p.ru_meter.cumulative_counts["eth_call"] == 22
    p.writer.close(); p.close()


def test_bootstrap_failure_counts_ru_keeps_reason_and_cools_down(tmp_path):
    chain = FakeChain(fail=True)
    p = _v3_pipeline(tmp_path, chain)
    meta = _v3_meta(POOL_V3)
    assert p._request_window_async(meta, 150) == "queued"
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_failed == 1)
    win = p.local_state_store.windows[POOL_V3]
    assert not win.initialized and win.init_reason.startswith("TICKSPACING_CALL_FAILED")
    assert len(chain.calls) == 1 and p.ru_meter.cumulative_counts["eth_call"] == 1
    # cooldown: no retry, no new request
    assert p._request_window_async(meta, 151) == "cooldown"
    assert p.prescreen_stats.bootstrap_skipped_cooldown == 1 and len(chain.calls) == 1
    # cooldown over -> retried
    p._bootstrap_fail_until[POOL_V3] = time.monotonic() - 1
    assert p._request_window_async(meta, 152) == "queued"
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_failed == 2)
    assert len(chain.calls) == 2
    _close(p)


def test_bootstrap_timeout_exception_still_counts_issued_requests(tmp_path):
    chain = FakeChain(raise_at=5)
    p = _v3_pipeline(tmp_path, chain)
    p._request_window_async(_v3_meta(POOL_V3), 150)
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_failed == 1)
    ps = p.prescreen_stats
    assert ps.bootstrap_jobs_timeout_or_exception == 1
    assert len(chain.calls) == 5 and ps.bootstrap_requests == 5  # the 5 issued requests are all counted
    assert p.ru_meter.cumulative_counts["eth_call"] == 5 and p.stats.cu_used == 26 * 5
    assert POOL_V3 not in p.local_state_store.windows or not p.local_state_store.windows[POOL_V3].initialized
    assert p._bootstrap_fail_until[POOL_V3] > time.monotonic()  # cooled down
    assert p.local_state_store.windows.get(POOL_V3) is None
    _close(p)


def test_bootstrap_cap_counts_inflight_and_is_never_overshot(tmp_path):
    gate = threading.Event()
    chain = FakeChain(gate=gate)
    p = _v3_pipeline(tmp_path, chain, local_bootstrap_request_cap=30, local_bootstrap_workers=2)
    for pool in (POOL_V3, POOL_V3B, POOL_V3C):
        assert p._request_window_async(_v3_meta(pool), 150) == "queued"
    assert chain.entered.wait(5)
    time.sleep(0.05)
    gate.set()
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok + p.prescreen_stats.bootstrap_jobs_failed == 3)
    ps = p.prescreen_stats
    assert len(chain.calls) == 30 and ps.bootstrap_requests == 30  # exactly the cap, in-flight included
    assert p._bootstrap_issued == 30
    assert p.ru_meter.cumulative_counts["eth_call"] == 30
    assert ps.bootstrap_jobs_ok == 1 and ps.bootstrap_jobs_failed == 2
    # a subsequent request is refused at enqueue time
    p._bootstrap_fail_until.clear()
    assert p._request_window_async(_v3_meta(POOL_V3C), 151) == "cap"
    assert ps.bootstrap_skipped_cap == 1
    _close(p)


def test_bootstrap_cap_checked_at_dequeue(tmp_path):
    chain = FakeChain()
    p = _v3_pipeline(tmp_path, chain, local_bootstrap_request_cap=20, local_bootstrap_workers=1)
    # two jobs queued back to back: the 2nd is dequeued after the cap is reached
    p._request_window_async(_v3_meta(POOL_V3), 150)
    p._request_window_async(_v3_meta(POOL_V3B), 150)
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok + p.prescreen_stats.bootstrap_jobs_failed == 2)
    assert len(chain.calls) == 20 and p.prescreen_stats.bootstrap_requests == 20
    assert p.prescreen_stats.bootstrap_jobs_ok == 1 and p.prescreen_stats.bootstrap_jobs_failed == 1
    _close(p)


def test_bootstrap_cu_budget_gate_restored(tmp_path):
    p = _v3_pipeline(tmp_path, cu_budget=26 * 20 - 1)
    assert p._request_window_async(_v3_meta(POOL_V3), 150) == "cu_budget"
    assert p.prescreen_stats.bootstrap_skipped_cu_budget == 1 and p.prescreen_stats.bootstrap_jobs_queued == 0
    p.stats.cu_used = 0
    p.config.cu_budget = 26 * 20  # exactly enough for one; in-flight estimate blocks the 2nd
    gate = threading.Event()
    p.client.gate = gate
    assert p._request_window_async(_v3_meta(POOL_V3), 150) == "queued"
    assert p._request_window_async(_v3_meta(POOL_V3B), 150) == "cu_budget"
    gate.set()
    _close(p)


def test_bootstrap_workers_configurable_and_no_pinned_block(tmp_path):
    p = _v3_pipeline(tmp_path, local_bootstrap_workers=3)
    assert len(p._bootstrap_workers) == 3
    p.feed_head = None
    p.log_clock = None
    assert p._request_window_async(_v3_meta(POOL_V3), None) == "no_pinned_block"
    assert p.prescreen_stats.bootstrap_skipped_no_pinned_block == 1
    _close(p)
    assert all(not t.is_alive() for t in p._bootstrap_workers) and p._bootstrap_workers == []


def test_age_based_refresh_is_non_blocking_and_failed_refresh_keeps_old_window(tmp_path):
    """--local-state-refresh-seconds is live: an aged window is re-bootstrapped in the background."""
    gate = threading.Event()
    chain = FakeChain(gate=gate)
    p = _v3_pipeline(tmp_path, chain, local_state_refresh_seconds=1800.0)
    assert p.local_state_store.refresh_interval_seconds == 1800.0
    old = _pinned_window(pinned=150)
    p.local_state_store.windows[POOL_V3] = old
    meta = _v3_meta(POOL_V3)
    assert p._request_window_async(meta, 160) == "fresh"
    old.last_refresh_monotonic_ns = time.monotonic_ns() - int(1801e9)  # aged
    t0 = time.monotonic()
    assert p._request_window_async(meta, 160) == "queued"  # returns immediately (worker is gated)
    assert time.monotonic() - t0 < 1.0 and p.prescreen_stats.bootstrap_refresh_queued == 1
    assert p.local_state_store.windows[POOL_V3] is old  # old window keeps serving meanwhile
    gate.set()
    assert _pump_until(p, lambda: p.local_state_store.windows[POOL_V3] is not old)
    assert p.local_state_store.windows[POOL_V3].pinned_block == 200
    # failed refresh keeps the (now old) good window
    good = p.local_state_store.windows[POOL_V3]
    good.refresh_jitter = 1.0
    good.last_refresh_monotonic_ns = time.monotonic_ns() - int(1801e9)
    p.client.fail = True
    assert p._request_window_async(meta, 170) == "queued"
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_failed == 1)
    assert p.local_state_store.windows[POOL_V3] is good and good.initialized
    _close(p)


def test_refresh_interval_is_mode_based_not_sentinel(tmp_path):
    """No `!= 300.0` sentinel: local mode always uses local_state_refresh_interval_seconds (even an
    explicit 300), audit mode always uses local_state_refresh_seconds."""
    wl = {POOL_A: _v2_meta(POOL_A), POOL_B: _v2_meta(POOL_B)}
    cases = [
        ("local_300", dict(prescreen="off", quote_mode="local", local_state_refresh_interval_seconds=300.0,
                           local_state_refresh_seconds=1800.0), 300.0, False),
        ("local_77", dict(prescreen="off", quote_mode="local", local_state_refresh_interval_seconds=77.0,
                          local_state_refresh_seconds=1800.0), 77.0, False),
        ("audit_300", dict(prescreen="audit", local_state_refresh_interval_seconds=300.0,
                           local_state_refresh_seconds=1800.0), 1800.0, True),
    ]
    for name, kw, expect, strict in cases:
        d = tmp_path / name
        d.mkdir()
        p = _make_pipeline(d, watchlist=wl, **kw)
        assert p.local_state_store.refresh_interval_seconds == expect, name
        assert p.local_state_store.strict_pinned is strict and (p._bootstrap_queue is not None) is strict, name
        _close(p)


def test_local_mode_keeps_sync_latest_bootstrap_and_cu_budget_gate(tmp_path):
    """--quote-mode local (prescreen off): original synchronous "latest" bootstrap, no threads, the
    cu_budget pre-check still gates it; only the RU record is now the real request count."""
    chain = FakeChain()
    wl = {POOL_V3: _v3_meta(POOL_V3)}
    p = _make_pipeline(tmp_path, watchlist=wl, client=chain, prescreen="off", quote_mode="local")
    assert p._bootstrap_queue is None and p._bootstrap_workers == []
    p._ensure_local_window(wl[POOL_V3], 150)
    assert len(chain.calls) == 20 and {c["ref"] for c in chain.calls} == {"latest"}
    assert all(c["thread"] == threading.get_ident() for c in chain.calls)  # synchronous
    w = p.local_state_store.windows[POOL_V3]
    assert w.initialized and w.pinned_block is None  # legacy, unpinned
    assert p.stats.cu_used == 26 * 20 and p.ru_meter.cumulative_counts["eth_call"] == 20
    p.writer.close(); p.close()
    (tmp_path / "b").mkdir()
    chain2 = FakeChain()
    p = _make_pipeline(tmp_path / "b", watchlist=wl, client=chain2, prescreen="off", quote_mode="local",
                       cu_budget=26 * 20 - 1)
    p._ensure_local_window(wl[POOL_V3], 150)
    assert chain2.calls == [] and POOL_V3 not in p.local_state_store.windows  # budget-exhausted: untouched
    p.writer.close(); p.close()


def test_mint_buffered_while_in_flight_then_replayed_with_block_gate(tmp_path):
    gate = threading.Event()
    chain = FakeChain(gate=gate)
    p = _v3_pipeline(tmp_path, chain)
    p._request_window_async(_v3_meta(POOL_V3), 150)
    p.handle_log(_mint_log(POOL_V3, 205, 50, 150, 5000, log_index=3), 1)   # > pinned 200: replay
    p.handle_log(_mint_log(POOL_V3, 199, 50, 150, 7777, log_index=4), 2)   # <= pinned: already in snapshot
    assert p.prescreen_stats.liquidity_logs_buffered == 2 and p.stats.mint_burn_modify_liquidity_logs_applied == 0
    gate.set()
    assert _pump_until(p, lambda: p.prescreen_stats.liquidity_logs_replayed == 2)
    win = p.local_state_store.windows[POOL_V3]
    assert win.ticks == {50: 5000, 150: -5000}
    assert p.stats.mint_burn_modify_liquidity_logs_applied == 1
    assert p.local_state_store.mint_burn_skipped_stale_block == 1
    _close(p)


def test_v4_bootstrap_hits_window_and_modify_liquidity_is_applied(tmp_path):
    """V4 key consistency: registry/watchlist/PoolStateStore/topics[1] all use the 0x pool_id; the
    bootstrapped window is stored under that SAME key, found by the quote path and needs_refresh,
    and a ModifyLiquidity log is applied to it."""
    chain = FakeChain()
    wl = {V4_ID: _v4_meta(V4_ID)}
    p = _make_pipeline(tmp_path, watchlist=wl, client=chain)
    p.feed_head = 200
    assert p._request_window_async(wl[V4_ID], 150) == "queued"
    assert _pump_until(p, lambda: V4_ID in p.local_state_store.windows)
    assert list(p.local_state_store.windows) == [V4_ID]  # NOT the 0x-stripped key
    assert len(chain.calls) == 19
    win = p.local_state_store.windows[V4_ID]
    assert win.initialized and win.pinned_block == 200
    assert p.local_state_store.needs_refresh(V4_ID, 210) is False
    assert p.local_state_store.needs_refresh(V4_ID[2:], 210) is False
    assert p._request_window_async(wl[V4_ID], 210) == "fresh"
    # the quote path finds it
    st = PoolState(pool=V4_ID, venue="v4", pair=(TOK0, TOK1), price=1.0, block_number=200, tx_hash=None,
                   log_index=0, updated_local_monotonic_ns=1, updated_wall_utc=time.time(),
                   sqrt_price_x96=2**96, liquidity=10**18, tick=0)
    leg = _quote_one_leg(wl[V4_ID], st, p.local_state_store.windows, TOK0, 10**12, None)
    assert leg.reason != "NO_LOCAL_TICK_WINDOW"
    # a ModifyLiquidity after the pinned block is applied to that window (+ active liquidity: tick 0 in [-10, 10))
    p.store.states[V4_ID] = st
    assert p.handle_log(_modify_log(V4_ID, 205, -10, 10, 1234, log_index=2), 1) == []
    assert p.stats.mint_burn_modify_liquidity_logs_applied == 1
    assert win.ticks == {-10: 1234, 10: -1234}
    assert st.liquidity == 10**18 + 1234
    _close(p)


def test_pin_taken_at_dequeue_not_at_enqueue(tmp_path):
    """A job that waited in the queue is pinned to the head at the moment a worker takes it."""
    gate = threading.Event()
    chain = FakeChain(gate=gate)
    p = _v3_pipeline(tmp_path, chain, local_bootstrap_workers=1)
    assert p._request_window_async(_v3_meta(POOL_V3), 150) == "queued"  # head 200 at enqueue
    assert chain.entered.wait(5)  # worker busy (gated) on job 1, pinned 200
    assert p._request_window_async(_v3_meta(POOL_V3B), 150) == "queued"  # waits in the queue
    p.feed_head = 260  # 60 blocks pass while queued (< max pin age 80)
    gate.set()
    assert _pump_until(p, lambda: POOL_V3B in p.local_state_store.windows)
    refs_b = {c["ref"] for c in chain.calls[20:]}
    assert {c["ref"] for c in chain.calls[:20]} == {hex(200)} and refs_b == {hex(260)}
    assert p.local_state_store.windows[POOL_V3B].pinned_block == 260
    _close(p)


def test_pin_expired_aborts_job_before_issuing_a_stale_block_request(tmp_path):
    gate = threading.Event()
    chain = FakeChain(gate=gate)
    p = _v3_pipeline(tmp_path, chain, local_bootstrap_workers=1, local_bootstrap_max_pin_age_blocks=80)
    assert p._request_window_async(_v3_meta(POOL_V3), 150) == "queued"
    assert chain.entered.wait(5)  # request 1 issued at pinned=200 (age 0), blocked in the RPC
    p.feed_head = 200 + 81  # the chain moved on while the bootstrap was running
    gate.set()
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_pin_expired == 1)
    ps = p.prescreen_stats
    assert len(chain.calls) == 1 and {c["ref"] for c in chain.calls} == {hex(200)}  # nothing sent with a stale pin
    assert ps.bootstrap_requests == 1 and p.ru_meter.cumulative_counts["eth_call"] == 1  # issued request counted
    assert ps.bootstrap_jobs_failed == 1 and ps.bootstrap_jobs_timeout_or_exception == 0
    assert p._bootstrap_fail_until[POOL_V3] > time.monotonic()  # normal failure cooldown
    assert p._request_window_async(_v3_meta(POOL_V3), 300) == "cooldown"
    w = p.local_state_store.windows.get(POOL_V3)
    assert w is None or not w.initialized
    _close(p)


def test_pin_within_age_limit_completes(tmp_path):
    gate = threading.Event()
    chain = FakeChain(gate=gate)
    p = _v3_pipeline(tmp_path, chain, local_bootstrap_workers=1, local_bootstrap_max_pin_age_blocks=80)
    p._request_window_async(_v3_meta(POOL_V3), 150)
    assert chain.entered.wait(5)
    p.feed_head = 200 + 80  # exactly at the limit: still allowed
    gate.set()
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok == 1)
    assert p.prescreen_stats.bootstrap_jobs_pin_expired == 0 and len(chain.calls) == 20
    _close(p)


def test_bootstrap_queue_is_bounded_and_excess_is_counted(tmp_path):
    gate = threading.Event()
    chain = FakeChain(gate=gate)
    wl = {f"0x{i:040x}": dict(_v3_meta(f"0x{i:040x}")) for i in range(1, 7)}
    p = _make_pipeline(tmp_path, watchlist=wl, client=chain, local_bootstrap_workers=1, local_bootstrap_queue_max=2)
    p.feed_head = 200
    pools = list(wl)
    assert p._request_window_async(wl[pools[0]], 150) == "queued"
    assert chain.entered.wait(5)  # job 1 taken by the worker; queue now empty
    assert p._request_window_async(wl[pools[1]], 150) == "queued"
    assert p._request_window_async(wl[pools[2]], 150) == "queued"
    assert p._request_window_async(wl[pools[3]], 150) == "queue_full"
    assert p._request_window_async(wl[pools[4]], 150) == "queue_full"
    assert p.prescreen_stats.bootstrap_skipped_queue_full == 2 and p.prescreen_stats.bootstrap_jobs_queued == 3
    assert pools[3] not in p._bootstrap_in_flight
    gate.set()
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok == 3)
    _close(p)


def _v3_swap_log(pool: str, block: int, log_index: int, sqrt: int, liquidity: int, tick: int) -> dict:
    from tools.shadow.amm_state import V3_SWAP_TOPICS
    data = "0x" + _w(0) + _w(0) + _w(sqrt) + _w(liquidity) + _i256(tick).hex()
    return {"address": pool, "topics": [V3_SWAP_TOPICS[0], "0x" + "00" * 32, "0x" + "00" * 32], "data": data,
            "blockNumber": hex(block), "transactionHash": "0x" + "99" * 32, "logIndex": hex(log_index),
            "blockHash": "0x" + "ab" * 32}


def test_install_overrides_older_state_with_snapshot_price_tick_liquidity(tmp_path):
    """A state no newer than the snapshot block takes the snapshot's sqrtPriceX96 + tick + liquidity
    TOGETHER (same pinned block), is re-stamped (pinned, block-minimum logIndex) so a later Swap
    log overwrites it, and the events after pinned are replayed on top. A newer state is left alone."""
    gate = threading.Event()
    chain = FakeChain(gate=gate)
    p = _v3_pipeline(tmp_path, chain)
    old_state = _v3_state(POOL_V3, 150, tick=77, liquidity=5, log_index=9)   # older than pinned 200
    old_state.sqrt_price_x96 = 12345
    new_state = _v3_state(POOL_V3B, 250, tick=33, liquidity=7)               # newer than pinned 200
    p.store.states[POOL_V3] = old_state
    p.store.states[POOL_V3B] = new_state
    p._request_window_async(_v3_meta(POOL_V3), 150)
    p._request_window_async(_v3_meta(POOL_V3B), 150)
    p.handle_log(_mint_log(POOL_V3, 205, -10, 10, 1000, log_index=2), 1)  # buffered; snapshot tick 0 in [-10, 10)
    gate.set()
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok == 2)
    # snapshot: sqrt 2**96, tick 0, liquidity 10**18 -- all three replaced together; Mint replayed on top
    assert (old_state.sqrt_price_x96, old_state.tick) == (2**96, 0)
    assert old_state.liquidity == 10**18 + 1000
    assert (old_state.block_number, old_state.log_index) == (200, None)
    assert (new_state.tick, new_state.liquidity, new_state.block_number) == (33, 7, 250)  # untouched
    ps = p.prescreen_stats
    assert ps.window_state_overrides == 1 and ps.window_liquidity_only_overrides == 0
    # a later Swap log (block 201, logIndex 0) passes the store's guard and overwrites the override
    upd = p.store.update_from_log(_v3_swap_log(POOL_V3, 201, 0, 2**96 + 5, 4242, 3), received_monotonic_ns=1)
    assert upd is not None and (upd.tick, upd.liquidity, upd.sqrt_price_x96) == (3, 4242, 2**96 + 5)
    # ... while a stale log at/below the snapshot block is still rejected (snapshot already includes it)
    assert p.store.update_from_log(_v3_swap_log(POOL_V3, 199, 4, 1, 1, 1), received_monotonic_ns=2) is None
    _close(p)


def test_install_without_snapshot_price_overrides_liquidity_only(tmp_path):
    p = _v3_pipeline(tmp_path)
    st = _v3_state(POOL_V3, 150, tick=77, liquidity=5, log_index=9)
    st.sqrt_price_x96 = 12345
    p.store.states[POOL_V3] = st
    win = _pinned_window(pinned=200, tick=0, liquidity=999)
    win.sqrt_price_x96 = None  # snapshot carries no price
    p._bootstrap_in_flight.add(POOL_V3)
    p._bootstrap_results.put((POOL_V3, win, 0, 200, None))
    p.pump_bootstrap_results()
    assert st.liquidity == 999 and st.tick == 77 and st.sqrt_price_x96 == 12345
    assert (st.block_number, st.log_index) == (150, 9)  # not re-stamped: price/tick were not replaced
    assert p.prescreen_stats.window_liquidity_only_overrides == 1 and p.prescreen_stats.window_state_overrides == 0
    # no tick either -> same fallback
    st2 = _v3_state(POOL_V3B, 150, tick=5, liquidity=5)
    p.store.states[POOL_V3B] = st2
    win2 = _pinned_window(pinned=200, tick=0, liquidity=888)
    win2.tick = None
    p._bootstrap_in_flight.add(POOL_V3B)
    p._bootstrap_results.put((POOL_V3B, win2, 0, 200, None))
    p.pump_bootstrap_results()
    assert st2.liquidity == 888 and st2.tick == 5 and p.prescreen_stats.window_liquidity_only_overrides == 2
    _close(p)


def test_cpu_time_budget_skips_and_counts(tmp_path, monkeypatch):
    p = _make_pipeline(tmp_path, local_audit_max_per_sec=10_000, local_audit_max_cpu_ms_per_sec=1e-6)
    p._audit_clock = lambda: 500.5
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: _fake_quote())
    for b in range(100, 104):
        _fire(p, b)
    ps = p.prescreen_stats
    assert ps.estimates_done == 1  # the first estimate exhausts the (tiny) budget
    assert ps.estimates_skipped_cpu_budget == p.stats.quotes_attempted - 1 >= 1
    assert ps.estimates_skipped_rate_limit == 0
    p._audit_clock = lambda: 501.5  # new second -> budget restored
    _fire(p, 104)
    assert ps.estimates_done == 2
    # 0 disables the CPU budget
    p.config.local_audit_max_cpu_ms_per_sec = 0.0
    before = ps.estimates_done
    _fire(p, 105)
    assert ps.estimates_done > before + 1
    _close(p)


def test_refresh_age_has_random_jitter(tmp_path):
    """Each installed window gets a refresh-age multiplier in [0.8, 1.2]; a window at 0.9x the
    interval refreshes only if its own multiplier is <= 0.9."""
    import random
    p = _v3_pipeline(tmp_path, local_state_refresh_seconds=1000.0, local_state_refresh_jitter=0.2)
    p._jitter_rng = random.Random(1)
    mults = []
    for pool in (POOL_V3, POOL_V3B, POOL_V3C):
        p._request_window_async(_v3_meta(pool), 150)
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok == 3)
    mults = [w.refresh_jitter for w in p.local_state_store.windows.values()]
    assert all(0.8 <= m <= 1.2 for m in mults) and len(set(mults)) == 3
    st = p.local_state_store
    for w in st.windows.values():
        w.last_refresh_monotonic_ns = time.monotonic_ns() - int(900e9)
    need = [st.needs_refresh(k, 0) for k in st.windows]
    assert need == [w.refresh_jitter <= 0.9 for w in st.windows.values()]
    # jitter 0 -> exactly 1.0
    p2 = _make_pipeline(tmp_path / "j", watchlist={POOL_V3: _v3_meta(POOL_V3)}, local_state_refresh_jitter=0.0) \
        if (tmp_path / "j").mkdir() is None else None
    p2.feed_head = 200
    p2._request_window_async(_v3_meta(POOL_V3), 150)
    assert _pump_until(p2, lambda: p2.prescreen_stats.bootstrap_jobs_ok == 1)
    assert p2.local_state_store.windows[POOL_V3].refresh_jitter == 1.0
    _close(p2)
    _close(p)


# ===========================================================================
# 4. LocalStateStore gating
# ===========================================================================
def _store_with(win: LocalTickWindow, key: str = POOL_V3, strict: bool = False) -> LocalStateStore:
    s = LocalStateStore()
    s.windows[key] = win
    s.strict_pinned = strict
    return s


def test_canonical_key_and_v4_init_uses_0x_key():
    assert canonical_pool_key("ABCD") == "0xabcd" and canonical_pool_key("0xABCD") == "0xabcd"
    s = LocalStateStore()
    w = s.init_v4_window(FakeChain(), V4_ID[2:].upper(), "0x8366a39cc670b4001a1121b8f6a443a643e40951", 10, 500,
                         block_ref=hex(300), current_block=300)
    assert list(s.windows) == [V4_ID] and w.pinned_block == 300
    w2 = s.init_v3_window(FakeChain(), POOL_V3.upper().replace("0X", "0x"), None, 500, block_ref="latest",
                          current_block=300)
    assert w2.pinned_block is None  # "latest" never counts as pinned
    w3 = s.init_v3_window(FakeChain(), POOL_V3B, None, 500, block_ref=hex(300), current_block=None)
    assert w3.pinned_block is None  # no known block -> not pinned


def test_liquidity_boundary_lower_inclusive_upper_exclusive():
    win = _pinned_window(pinned=500, tick=100, liquidity=1_000_000)
    s = _store_with(win)
    st = _v3_state(POOL_V3, 500, tick=100, liquidity=1_000_000)
    assert s.apply_v3_mint(POOL_V3, 100, 200, 10, block_number=501, state=st, log_index=1)  # tick == lower: in
    assert win.liquidity == 1_000_010 and st.liquidity == 1_000_010
    assert s.apply_v3_mint(POOL_V3, 0, 100, 99, block_number=502, state=st, log_index=1)  # tick == upper: out
    assert win.liquidity == 1_000_010 and st.liquidity == 1_000_010
    assert s.apply_v3_burn(POOL_V3, 100, 200, 10, block_number=503, state=st, log_index=1)  # burn removes it again
    assert win.liquidity == 1_000_000 and st.liquidity == 1_000_000
    # liquidityNet bookkeeping: +delta at lower, -delta at upper (tick 100 is the upper of one, lower of the other)
    assert win.ticks == {0: 99, 100: -99, 200: 0}


def test_block_gate_duplicates_and_same_block_ordering():
    win = _pinned_window(pinned=500, tick=100, liquidity=1_000_000)
    s = _store_with(win)
    st = _v3_state(POOL_V3, 501, tick=100, liquidity=1_000_000, log_index=5)  # last Swap: (501, 5)
    assert not s.apply_v3_mint(POOL_V3, 50, 150, 1, block_number=500, state=st, log_index=9)  # <= pinned
    assert s.mint_burn_skipped_stale_block == 1
    # same block, event BEFORE the Swap (idx 3 < 5): tick map patched, active liquidity already in the Swap
    assert s.apply_v3_mint(POOL_V3, 50, 150, 100, block_number=501, state=st, log_index=3)
    assert st.liquidity == 1_000_000 and win.liquidity == 1_000_000 and s.mint_burn_liquidity_already_in_state == 1
    assert win.ticks == {50: 100, 150: -100}
    # same block, event AFTER the Swap (idx 7 > 5): active liquidity patched
    assert s.apply_v3_mint(POOL_V3, 50, 150, 10, block_number=501, state=st, log_index=7)
    assert st.liquidity == 1_000_010
    # exact duplicate is skipped
    assert not s.apply_v3_mint(POOL_V3, 50, 150, 10, block_number=501, state=st, log_index=7)
    assert s.mint_burn_skipped_duplicate == 1 and st.liquidity == 1_000_010
    # out-of-order but NEW (idx 6 arrives after idx 7): applied (commutative tick patch)
    assert s.apply_v3_mint(POOL_V3, 50, 150, 1, block_number=501, state=st, log_index=6)
    assert win.ticks == {50: 111, 150: -111} and st.liquidity == 1_000_011
    assert not s.apply_v3_mint(POOL_V3, 50, 150, 1, block_number=None, state=st, log_index=8)
    assert s.mint_burn_skipped_no_block == 1


def test_pinned_zero_or_latest_disables_mint_burn_in_strict_mode_and_legacy_keeps_old_behavior():
    # audit (strict) store: an unpinned window is never patched
    w = _pinned_window(pinned=500)
    w.pinned_block = None  # "latest" / block 0
    s = _store_with(w, strict=True)
    assert not s.apply_v3_mint(POOL_V3, 0, 200, 5, block_number=501, log_index=1)
    assert s.mint_burn_skipped_unpinned == 1 and w.ticks == {}
    w0 = _pinned_window(pinned=0)
    assert not _store_with(w0, strict=True).apply_v3_mint(POOL_V3, 0, 200, 5, block_number=501, log_index=1)
    # legacy (local mode) store: original behaviour -- ticks only, no gating, no liquidity change
    lw = _pinned_window(pinned=500)
    lw.pinned_block = None
    ls = _store_with(lw, strict=False)
    st = _v3_state(POOL_V3, 500)
    assert ls.apply_v3_mint(POOL_V3, 0, 200, 5, block_number=10, state=st)
    assert lw.ticks == {0: 5, 200: -5} and lw.liquidity == 1_000_000 and st.liquidity == 1_000_000


def test_apply_on_missing_or_uninitialized_window_is_noop():
    s = LocalStateStore()
    assert not s.apply_v3_mint(POOL_V3, 0, 10, 1, block_number=5, log_index=1)
    s.windows[POOL_V3] = LocalTickWindow(initialized=False, pinned_block=1)
    assert not s.apply_v3_mint(POOL_V3, 0, 10, 1, block_number=5, log_index=1)


# ===========================================================================
# 5. model_family
# ===========================================================================
def test_model_family_matches_contract_constants():
    """UniversalOpportunityQuoter.sol:48-51: MODEL_V3_EXACT=1, MODEL_V2_ADAPTER_VERIFIED_FEE=2, MODEL_V4_EXACT=3."""
    sol = (ROOT / "contracts" / "UniversalOpportunityQuoter.sol").read_text(encoding="utf-8")
    import re
    consts = {m.group(1): int(m.group(2)) for m in re.finditer(r"uint8 public constant (MODEL_\w+) = (\d+);", sol)}
    assert model_family({"is_v3": True}) == consts["MODEL_V3_EXACT"] == 1
    assert model_family({}) == model_family({"is_v3": False, "is_v4": False}) == consts["MODEL_V2_ADAPTER_VERIFIED_FEE"] == 2
    assert model_family({"is_v4": True}) == consts["MODEL_V4_EXACT"] == 3
    assert model_family({"is_v4": True, "is_v3": True}) == 3


def test_local_quote_result_carries_model_family():
    sig, mc, me, states = _v2_estimate_inputs()
    q, _ = local_quote_two_leg(TOK1, TOK0, 100 * 10**6, mc, me, states[POOL_A], states[POOL_B], {},
                               v2_fee_table=FEE_TABLE, tok_quote_decimals=6)
    assert (q.model_cheap, q.model_expensive) == (2, 2)
    win = _pinned_window(pinned=1, tick=0)
    win.min_observed_tick, win.max_observed_tick, win.tick_spacing = -10000, 10000, 10
    win.ticks = {-1000: 10**18, 1000: -(10**18)}
    st3 = _v3_state(POOL_V3, 100, tick=0, liquidity=10**18)
    q, _ = local_quote_two_leg(TOK1, TOK0, 10**6, _v3_meta(POOL_V3), mc, st3, states[POOL_A],
                               {POOL_V3: win}, v2_fee_table=FEE_TABLE, tok_quote_decimals=6)
    assert q.ok or "LEG" in q.reason
    if q.ok:
        assert (q.model_cheap, q.model_expensive) == (1, 2)


# ===========================================================================
# 6. LocalAuditWriter
# ===========================================================================
def test_audit_writer_max_rows_and_close_flush(tmp_path):
    path = tmp_path / "a.jsonl"
    w = LocalAuditWriter(path, max_rows=3)
    w.start()
    results = [w.write_row({"i": i}) for i in range(5)]
    assert results == [True, True, True, False, False]
    w.close()
    st = w.stats()
    assert st["rows_written"] == 3 and st["rows_dropped_cap"] == 2 and st["rows_dropped"] == 2
    assert len(_rows(path)) == 3


def test_audit_writer_close_flushes_everything_queued(tmp_path):
    path = tmp_path / "a.jsonl"
    w = LocalAuditWriter(path, max_rows=10_000)
    w.start()
    for i in range(2000):
        w.write_row({"i": i})
    w.close()
    assert len(_rows(path)) == 2000 and w.stats()["rows_written"] == 2000 and w.stats()["queue_depth"] == 0


def test_audit_writer_thread_failure_is_counted_and_visible(tmp_path):
    bad = tmp_path / "adir"
    bad.mkdir()  # a directory: open(..., "a") fails inside the writer thread
    w = LocalAuditWriter(bad, max_rows=100)
    w.start()
    w.write_row({"i": 1})
    assert _wait(lambda: w.stats()["writer_failed"])
    st = w.stats()
    assert st["write_errors"] >= 1 and st["last_error"]
    assert w.write_row({"i": 2}) is False and w.stats()["rows_dropped_writer_failed"] >= 1
    w.close()


def test_audit_writer_serialization_error_counted_other_rows_written(tmp_path):
    path = tmp_path / "a.jsonl"
    w = LocalAuditWriter(path, max_rows=100)
    w.start()
    w.write_row({"ok": 1})
    w.write_row({(1, 2): "tuple keys are not JSON"})
    w.write_row({"ok": 2})
    w.close()
    st = w.stats()
    assert st["rows_failed_serialize"] == 1 and st["write_errors"] == 1 and st["rows_written"] == 2
    assert [r["ok"] for r in _rows(path)] == [1, 2]


def test_pipeline_stats_expose_writer_drops_and_errors(tmp_path, monkeypatch):
    p = _make_pipeline(tmp_path, local_audit_max_rows=1)
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: _fake_quote())
    _fire(p, 100)
    _fire(p, 101)
    s = p.stats_summary()["local_prescreen"]
    n_dropped = p.stats.quotes_attempted - 1
    assert n_dropped >= 1
    assert s["audit_writer"]["rows_dropped_cap"] == n_dropped and s["audit_rows_dropped"] == n_dropped
    assert "audit_write_errors" in s
    _close(p)
    final = p.stats_summary()["local_prescreen"]  # still readable after close
    assert final["audit_writer"]["rows_written"] == 1 and final["audit_rows_dropped"] == n_dropped


# ===========================================================================
# 7. analyze_local_audit.py
# ===========================================================================
def test_wilson_known_values():
    assert compute_wilson_lower_bound(30, 30) == pytest.approx(0.8865, abs=5e-5)
    assert compute_wilson_lower_bound(34, 35) == pytest.approx(0.8547, abs=5e-5)
    assert compute_wilson_lower_bound(95, 100) == pytest.approx(0.8882, abs=5e-5)
    assert compute_wilson_lower_bound(0, 0) == 0.0


def test_percentiles_linear_interpolation():
    assert compute_percentiles([1, 2, 3, 4], [50, 99])[50] == pytest.approx(2.5)
    assert compute_percentiles([5], [99])[99] == 5


def _row(**kw) -> Dict[str, Any]:
    r = {"pool_type": "v3/v3", "is_hooked": False, "local_ok": True, "local_reason": "OK",
         "local_best_net_usd": 0.5, "size_usd": 100.0, "local_latency_ms": 1.0, "onchain_ok": True,
         "onchain_net_usd": 0.5, "delta_gross_bps": 0.5, "delta_gross_usd": 0.005,
         # R20-LQ2: G2 is judged on clean rows (no later same-block swap on either leg); these rows are clean
         "later_same_block_swap_cheap": False, "later_same_block_swap_expensive": False,
         # R20-LPON-FIX2: a row without this key has no grid information and is replayed as untrusted_pass
         "local_partial_grid_reason": None}
    r.update(kw)
    return r


def _write(path: Path, rows) -> Path:
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return path


def test_margin_is_scaled_by_size_usd_not_gross_or_raw_units():
    # 1 bps of a $10,000 notional = $1.00 margin, regardless of the (tiny) gross / raw token units
    r = _row(size_usd=10_000.0, onchain_gross_usd=0.05, local_best_size=10_000 * 10**6, local_best_net_usd=-0.9)
    assert local_margin_usd(r, m_abs=0.0, m_bps=1.0) == pytest.approx(1.0)
    assert local_margin_usd(r, m_abs=2.0, m_bps=1.0) == pytest.approx(2.0)  # max(m_abs, bps part)
    assert local_decision(r, 0.0, 1.0, 0.0) == (True, "positive")  # -0.9 >= 0 - 1.0
    assert local_decision(r, 0.0, 0.5, 0.0) == (False, "negative")  # -0.9 <  0 - 0.5
    # fall-backs: no `size_usd` -> local_best_size_usd -> onchain_size_usd
    r2 = {k: v for k, v in r.items() if k != "size_usd"}
    r2["local_best_size_usd"] = 2_000.0
    assert local_margin_usd(r2, 0.0, 10.0) == pytest.approx(2.0)


def test_untrusted_rows_count_as_pass_and_all_rows_are_the_denominator(tmp_path):
    rows = [_row() for _ in range(3)]  # 3 trusted positives (net 0.5 >= 0)
    rows += [_row(local_ok=False, local_reason="LOCAL_STATE_NOT_INITIALIZED:cheap:X", local_best_net_usd=None,
                  onchain_net_usd=0.4, local_latency_ms=999.0, delta_gross_bps=None, delta_gross_usd=None)]
    rows += [_row(local_best_net_usd=-0.5, onchain_net_usd=-0.5) for _ in range(6)]  # trusted negatives
    res = parse_audit_file(_write(tmp_path / "a.jsonl", rows), total_signals=1000)
    s = res["strata"]["ALL"]
    assert s["denominators"] == {"rows": 10, "local_ok_rows": 9, "untrusted_rows": 1, "onchain_ok_rows": 10,
                                 "delta_rows": 9, "latency_rows": 9}
    assert s["local_pass_count"] == 4 and s["pass_rate"] == pytest.approx(0.4)  # 3 positive + 1 untrusted
    assert s["decision_counts"] == {"positive": 3, "untrusted": 1, "negative": 6}
    assert s["local_reason_counts"]["LOCAL_STATE_NOT_INITIALIZED:cheap:X"] == 1 and s["local_reason_counts"]["OK"] == 9
    assert res["reason_counts"] == s["local_reason_counts"] and res["audited_fraction_of_signals"] == 0.01
    # the untrusted positive (net 0.4 >= 0.10) is recalled BY PASSING, flagged separately from trusted recall
    assert s["pos_samples_n"] == 4 and s["pos_recalled_k"] == 4 and s["pos_recalled_by_local_trusted_k"] == 3
    # its 999 ms latency must not reach the latency percentiles (local_ok rows only)
    assert s["latency_ms_p99"] == pytest.approx(1.0)


def test_delta_and_latency_percentiles_use_ok_rows_only(tmp_path):
    rows = [_row(delta_gross_bps=float(i), delta_gross_usd=i / 100.0, local_latency_ms=float(i)) for i in range(1, 101)]
    # junk that must be ignored: local not ok but carrying numbers; onchain not ok but carrying a delta
    rows += [_row(local_ok=False, delta_gross_bps=500.0, delta_gross_usd=50.0, local_latency_ms=500.0)]
    rows += [_row(onchain_ok=False, delta_gross_bps=500.0, delta_gross_usd=50.0)]
    s = parse_audit_file(_write(tmp_path / "a.jsonl", rows))["strata"]["ALL"]
    assert s["delta_gross_sample_count"] == 100
    assert s["delta_gross_bps_p99"] == pytest.approx(99.01, abs=0.01) and s["delta_gross_usd_p99"] == pytest.approx(0.9901, abs=1e-3)
    assert s["latency_ms_p99"] == pytest.approx(compute_percentiles([float(i) for i in range(1, 101)] + [1.0], [99.0])[99.0], abs=1e-3)


def test_empty_file_and_insufficient_verdict(tmp_path):
    res = parse_audit_file(_write(tmp_path / "e.jsonl", []))
    assert res["total_lines"] == 0 and res["strata"]["ALL"]["verdict"] == "INSUFFICIENT_SAMPLES"
    assert res["strata"]["ALL"]["pass_rate"] is None and res["strata"]["ALL"]["delta_gross_bps_p99"] is None
    assert "INSUFFICIENT_SAMPLES" in render_markdown_report(res)  # renders without dividing by zero
    # 29 positives: not enough; 30: evaluated
    def mk(n_pos: int):
        return [_row() for _ in range(n_pos)] + [_row(local_best_net_usd=-1, onchain_net_usd=-1) for _ in range(500)]
    assert parse_audit_file(_write(tmp_path / "p29.jsonl", mk(29)))["strata"]["ALL"]["verdict"] == "INSUFFICIENT_SAMPLES"
    # 30 positives is evaluated (not INSUFFICIENT) -- and 30/30 has Wilson lower bound 0.8865 < 0.90 -> FAIL;
    # 40/40 (0.912) passes
    assert parse_audit_file(_write(tmp_path / "p30.jsonl", mk(30)))["strata"]["ALL"]["verdict"] == "FAIL"
    assert parse_audit_file(_write(tmp_path / "p40.jsonl", mk(40)))["strata"]["ALL"]["verdict"] == "PASS"
    (tmp_path / "bad.jsonl").write_text("not json\n{}\n[1]\n", encoding="utf-8")
    assert parse_audit_file(tmp_path / "bad.jsonl")["bad_lines"] == 2


def test_gate_verdicts_pass_and_each_gate_can_fail(tmp_path):
    base = [_row() for _ in range(35)] + [_row(local_best_net_usd=-1, onchain_net_usd=-1) for _ in range(500)]
    assert parse_audit_file(_write(tmp_path / "ok.jsonl", base))["strata"]["v3/v3"]["verdict"] == "PASS"
    # recall: 5 of 35 positives missed -> 30/35 = 85.7% -> FAIL
    miss = [_row(local_best_net_usd=-1) if i < 5 else _row() for i in range(35)] + base[35:]
    s = parse_audit_file(_write(tmp_path / "miss.jsonl", miss))["strata"]["v3/v3"]
    assert s["recall"] == pytest.approx(30 / 35, abs=1e-4) and s["g3_recall_pass"] is False and s["verdict"] == "FAIL"
    # 34/35: recall 97.1% but Wilson lower bound 85.5% < 90% -> FAIL
    one = [_row(local_best_net_usd=-1)] + [_row() for _ in range(34)] + base[35:]
    s = parse_audit_file(_write(tmp_path / "one.jsonl", one))["strata"]["v3/v3"]
    assert s["recall"] >= 0.95 and s["wilson_95_lower"] == pytest.approx(0.8547, abs=5e-4) and s["verdict"] == "FAIL"
    # pass rate > 8%
    hi = [_row() for _ in range(35)] + [_row() for _ in range(100)] + [_row(local_best_net_usd=-1, onchain_net_usd=-1) for _ in range(100)]
    assert parse_audit_file(_write(tmp_path / "hi.jsonl", hi))["strata"]["v3/v3"]["g6_pass_rate_pass"] is False
    # latency p99 > 5ms
    slow = [dict(r, local_latency_ms=6.0) for r in base]
    assert parse_audit_file(_write(tmp_path / "slow.jsonl", slow))["strata"]["v3/v3"]["g7_latency_pass"] is False
    # delta p99 > 3bps
    bad = [dict(r, delta_gross_bps=4.0) for r in base]
    assert parse_audit_file(_write(tmp_path / "bad2.jsonl", bad))["strata"]["v3/v3"]["g2_delta_gross_pass"] is False
    # delta p99 > $0.03 while bps is fine
    bad = [dict(r, delta_gross_usd=0.05) for r in base]
    assert parse_audit_file(_write(tmp_path / "bad3.jsonl", bad))["strata"]["v3/v3"]["g2_delta_gross_pass"] is False
    # no delta samples at all: G2 cannot be evaluated -> not a PASS
    none = [dict(r, delta_gross_bps=None, delta_gross_usd=None) for r in base]
    s = parse_audit_file(_write(tmp_path / "none.jsonl", none))["strata"]["v3/v3"]
    assert s["g2_delta_gross_pass"] is None and s["verdict"] == "FAIL"


def test_margin_changes_recall_and_pass_rate_end_to_end(tmp_path):
    # positives whose local net is slightly negative: only recalled when the bps margin (on size_usd) is large enough
    rows = [_row(local_best_net_usd=-0.05, size_usd=10_000.0) for _ in range(30)] + \
           [_row(local_best_net_usd=-1.0, onchain_net_usd=-1.0, size_usd=100.0) for _ in range(300)]
    f = _write(tmp_path / "m.jsonl", rows)
    none = parse_audit_file(f, m_abs=0.0, m_bps=0.0)["strata"]["ALL"]
    wide = parse_audit_file(f, m_abs=0.0, m_bps=1.0)["strata"]["ALL"]  # 1 bps of $10k = $1; of $100 = $0.01
    assert none["pos_recalled_k"] == 0 and wide["pos_recalled_k"] == 30
    assert wide["local_pass_count"] == 30  # the $100-size negatives (net -1.0 < -0.01) stay dropped


def test_markdown_report_and_cli(tmp_path, capsys):
    from tools.shadow import analyze_local_audit as mod
    f = _write(tmp_path / "a.jsonl", [_row() for _ in range(40)] + [_row(local_ok=False, local_reason="UNVERIFIED_V2_FEE:cheap:x")])
    out_md, out_js = tmp_path / "r.md", tmp_path / "r.json"
    sys.argv = ["analyze", str(f), "--m-bps", "1", "--out-md", str(out_md), "--out-json", str(out_js)]
    assert mod.main() == 0
    md = out_md.read_text(encoding="utf-8")
    assert "# 本地预筛校准分析报告" in md and "`v3/v3`" in md and "UNVERIFIED_V2_FEE:cheap:x" in md
    assert json.loads(out_js.read_text(encoding="utf-8"))["strata"]["ALL"]["denominators"]["rows"] == 41
