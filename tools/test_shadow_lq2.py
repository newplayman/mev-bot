#!/usr/bin/env python3
"""
tools/test_shadow_lq2.py -- R20-LQ2 zero-network tests for the SQ5 residual fixes
(analysis/LOCAL_QUOTE_RESIDUALS_SQ5_CN.md):
  1. UNSUPPORTED_V3_VARIANT (static TOML list): reason code, drop-candidate wiring (audit records, on drops),
     no bootstrap request for a listed pool, never fed by runtime failures;
  2. first market-refs refresh at startup (audit/on only; off keeps its pre-change timing);
  3. V3 fee() read in the batch bootstrap (success / differs / failure / opt-in) and its use by the local quote;
  4. same-block later-swap tracking and the audit-row fields (signal_block, signal_log_index, later_* flags);
  5. audit-row extras: ticks_crossed_leg1/2, fee_pips_leg1/2, window n_ticks;
  6. analyze_local_audit: G2 on clean rows, per-pool constant bias, de-duplicated G3, drop-candidate G6 with the
     new reason, re-labelling of old SLOT0 rows.
Off-mode / quote-path byte-identity is covered by test_local_prescreen_audit.py's snapshot tests (unchanged).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.shadow.local_quote as lq
import tools.shadow.pipeline as pm
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick
from tools.shadow.analyze_local_audit import compute_pool_bias, is_clean_row, parse_audit_file, render_markdown_report
from tools.shadow.local_audit import DROP_CANDIDATE_REASON_PREFIXES, is_drop_candidate_reason
from tools.shadow.local_quote import (
    LocalPrescreenResult,
    _quote_one_leg,
    local_prescreen_estimate,
    local_quote_two_leg,
    prescreen_decide,
    prescreen_drop_bucket,
)
from tools.shadow.local_state import SEL_FEE, LocalStateStore, LocalTickWindow
from tools.shadow.unsupported_variants import (
    DEFAULT_UNSUPPORTED_V3_VARIANTS_PATH,
    UnsupportedV3Variants,
    load_unsupported_v3_variants,
)
from tools.test_local_prescreen_audit import (
    FEE_TABLE,
    POOL_A,
    POOL_B,
    POOL_V3,
    POOL_V3B,
    V2_SYNC_TOPIC,
    FakeChain,
    _close,
    _fake_quote,
    _make_pipeline,
    _rows,
    _signal,
    _v2_estimate_inputs,
    _v2_meta,
    _v2_state,
    _v3_meta,
    _v3_state,
    _wait,
)
from tools.test_shadow_local_batch import (
    SEL_TICK_SPACING,
    ChainModel,
    V3Model,
    _batch_pipeline,
    _layout,
    _pad,
    _w,
)

FACTORY_16 = "0x16494a80e08bcb9285d87b67149d7b01774d82f8"
FACTORY_F0 = "0xf03875b5ec5eac83cab83a6c2ab17844304aa7a0"
POOL_7A35 = "0x7a35168956f129c032ec035cc47383a605a71df0"
VARIANTS = UnsupportedV3Variants(factories=frozenset({FACTORY_16}), pools=frozenset({POOL_V3B}))


def _variant_meta(pool: str = POOL_7A35, factory: str = FACTORY_16) -> Dict[str, Any]:
    d = _v3_meta(pool)
    d["factory"] = factory
    return d


def _sync_idx(pool: str, block: int, log_index: int, r1: int, tx: str = "0xa") -> dict:
    """V2 Sync log with an explicit logIndex (the audit helper pins it to 0)."""
    data = "0x" + (10_000 * 10**18).to_bytes(32, "big").hex() + (r1 * 10**6).to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data, "blockNumber": hex(block),
            "transactionHash": tx, "logIndex": hex(log_index), "blockHash": "0x" + "ab" * 32}


# ===========================================================================
# 1. UNSUPPORTED_V3_VARIANT
# ===========================================================================
def test_config_file_lists_the_two_sq5_factories_and_seven_pools():
    v = load_unsupported_v3_variants()
    assert DEFAULT_UNSUPPORTED_V3_VARIANTS_PATH.name == "unsupported_v3_variants.toml"
    assert {FACTORY_16, FACTORY_F0}.issubset(v.factories)
    assert 7 <= len(v.pools) and POOL_7A35 in v.pools
    text = DEFAULT_UNSUPPORTED_V3_VARIANTS_PATH.read_text(encoding="utf-8")
    assert "SQ5" in text and "never" in text.lower()  # source + the "no runtime auto-listing" rule are documented


def test_match_by_factory_then_pool_and_only_for_v3():
    assert VARIANTS.match(_variant_meta()) == FACTORY_16  # factory hit (preferred)
    assert VARIANTS.match(_v3_meta(POOL_V3B)) == POOL_V3B  # pool hit, no factory in the meta
    assert VARIANTS.match(_v3_meta(POOL_V3)) is None  # ordinary V3
    assert VARIANTS.match(dict(_variant_meta(), pool=POOL_7A35.upper().replace("0X", "0x"),
                               factory=FACTORY_16.upper().replace("0X", "0x"))) == FACTORY_16  # case-insensitive
    v4 = dict(_variant_meta(), is_v3=False, is_v4=True)
    assert VARIANTS.match(v4) is None  # V4 pools are never matched
    assert VARIANTS.match(dict(_v2_meta(POOL_A), factory=FACTORY_16)) is None  # V2 neither


def test_bad_toml_address_is_rejected(tmp_path):
    f = tmp_path / "v.toml"
    f.write_text('factories = ["0x1234"]\n', encoding="utf-8")
    with pytest.raises(ValueError):
        load_unsupported_v3_variants(f)


def test_reason_code_names_side_and_factory_and_is_a_drop_candidate():
    sig, mc, me, states = _v2_estimate_inputs()
    r = local_prescreen_estimate(sig, mc, _variant_meta(me["pool"]), states, {}, eth_price_usd=2700.0,
                                 v2_fee_table=FEE_TABLE, base_fee_wei=10**9, unsupported_v3_variants=VARIANTS)
    assert not r.ok and r.reason == f"UNSUPPORTED_V3_VARIANT:expensive:{FACTORY_16}"
    assert is_drop_candidate_reason(r.reason) and "UNSUPPORTED_V3_VARIANT" in DROP_CANDIDATE_REASON_PREFIXES
    assert lq.is_drop_candidate_reason(r.reason)
    # pool-list hit names the pool; cheap side
    r = local_prescreen_estimate(sig, _v3_meta(POOL_V3B), me, states, {}, eth_price_usd=2700.0,
                                 v2_fee_table=FEE_TABLE, base_fee_wei=10**9, unsupported_v3_variants=VARIANTS)
    assert r.reason == f"UNSUPPORTED_V3_VARIANT:cheap:{POOL_V3B}"


def test_variant_reason_is_not_masked_by_other_side_untrusted_reason():
    sig, mc, me, states = _v2_estimate_inputs()
    unverified_v2 = dict(mc, factory="0xunknown", fee=30)  # would give UNVERIFIED_V2_FEE:cheap
    r = local_prescreen_estimate(sig, unverified_v2, _variant_meta(me["pool"]), states, {}, eth_price_usd=2700.0,
                                 v2_fee_table=FEE_TABLE, base_fee_wei=10**9, unsupported_v3_variants=VARIANTS)
    assert r.reason.startswith("UNSUPPORTED_V3_VARIANT:expensive")


def test_without_a_list_nothing_changes_and_runtime_failures_never_list_a_pool():
    sig, mc, me, states = _v2_estimate_inputs()
    var = _variant_meta(me["pool"])
    # no list passed (off-equivalent / default): the old reason, unchanged
    r = local_prescreen_estimate(sig, mc, var, states, {}, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE,
                                 base_fee_wei=10**9)
    assert not r.reason.startswith("UNSUPPORTED_V3_VARIANT")
    assert r.reason.startswith("LOCAL_STATE_NOT_INITIALIZED:expensive")  # the pre-LQ2 reason
    # the list object is immutable: nothing in the runtime can append to it
    with pytest.raises(Exception):
        VARIANTS.pools.add("0x" + "11" * 20)  # type: ignore[attr-defined]
    with pytest.raises(Exception):
        VARIANTS.pools = frozenset()  # type: ignore[misc]


def test_prescreen_decide_drops_variant_like_v2_factory_and_holdout_still_samples_it():
    res = LocalPrescreenResult(ok=False, reason=f"UNSUPPORTED_V3_VARIANT:cheap:{FACTORY_16}")
    dec, is_h, _, _, why = prescreen_decide(res, min_net_profit_usd=0.10, holdout_pct=0.0)
    assert dec == "drop" and is_h is False and "UNSUPPORTED_V3_VARIANT" in why
    assert prescreen_drop_bucket(why) == "unsupported_v3_variant"
    assert prescreen_drop_bucket("UNSUPPORTED_V2_FACTORY:x") == "unsupported_factory"  # unchanged
    dec, is_h, _, _, why = prescreen_decide(res, min_net_profit_usd=0.10, holdout_pct=100.0,
                                            rng=__import__("random").Random(1))
    assert dec == "holdout" and is_h is True  # the low-frequency on-chain spot check survives
    # a plain untrusted reason is still a pass (unchanged)
    dec, *_ = prescreen_decide(LocalPrescreenResult(ok=False, reason="LOCAL_STATE_NOT_INITIALIZED:cheap:X"),
                               min_net_profit_usd=0.10, holdout_pct=0.0)
    assert dec == "untrusted_pass"


def _variant_pipeline(tmp_path, mode: str, monkeypatch=None, **cfg) -> pm.SignalPipeline:
    """Two pools fed with V2 Sync logs (the detector only needs states); POOL_B's META is a listed V3 variant,
    so the estimate stops at the variant check before it would ever look at the pool's state."""
    wl = {POOL_A: _v2_meta(POOL_A), POOL_B: _variant_meta(POOL_B)}
    kw: Dict[str, Any] = dict(unsupported_v3_variants=VARIANTS, local_audit_path=tmp_path / "local_audit.jsonl")
    if mode == "on":
        kw.update(min_net_profit_usd=0.10, prescreen_holdout_pct=0.0, prescreen_drop_sample_pct=100.0,
                  signals_jsonl_path=tmp_path / "signals.jsonl")
    kw.update(cfg)
    return _make_pipeline(tmp_path, watchlist=wl, prescreen=mode, **kw)


def test_on_mode_drops_unsupported_variant_signal_and_never_quotes_it(tmp_path, monkeypatch):
    calls: List[int] = []
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: (calls.append(1), _fake_quote())[1])
    p = _variant_pipeline(tmp_path, "on")
    orders = p.handle_log(_sync_idx(POOL_A, 100, 1, 20_000_000, "0xa"), 1)
    orders += p.handle_log(_sync_idx(POOL_B, 100, 2, 21_000_000, "0xb"), 2)
    assert orders == [] and calls == []  # dropped before eth_call
    assert p.stats.signals_dropped_local_prescreen == 1
    assert p.stats.signals_dropped_local_prescreen_by_reason == {"unsupported_v3_variant": 1}
    assert p.prescreen_stats.prescreen_dropped == 1
    _close(p)
    rows = _rows(tmp_path / "local_audit.jsonl")
    assert len(rows) == 1 and rows[0]["decision"] == "drop"
    assert rows[0]["local_reason"] == f"UNSUPPORTED_V3_VARIANT:expensive:{FACTORY_16}"
    assert rows[0]["signal_block"] == 100 and rows[0]["signal_log_index"] == 2  # new fields also on drop rows
    assert rows[0]["later_same_block_swap_cheap"] is None


def test_audit_mode_only_records_the_variant_reason_and_still_quotes(tmp_path, monkeypatch):
    calls: List[int] = []
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: (calls.append(1), _fake_quote())[1])
    p = _variant_pipeline(tmp_path, "audit")
    p.handle_log(_sync_idx(POOL_A, 100, 1, 20_000_000, "0xa"), 1)
    orders = p.handle_log(_sync_idx(POOL_B, 100, 2, 21_000_000, "0xb"), 2)
    assert len(orders) == 1 and calls == [1]  # audit never drops
    _close(p)
    rows = _rows(tmp_path / "local_audit.jsonl")
    assert len(rows) == 1 and rows[0]["local_ok"] is False and rows[0]["onchain_ok"] is True
    assert rows[0]["local_reason"].startswith("UNSUPPORTED_V3_VARIANT:expensive:")


def test_listed_pool_is_never_bootstrapped_but_an_ordinary_pool_still_is(tmp_path):
    chain = ChainModel(v3={POOL_V3: V3Model(10, 0, {})})
    p = _batch_pipeline(tmp_path, chain, unsupported_v3_variants=VARIANTS)
    assert p._request_window_async(_variant_meta(POOL_7A35), 150) == "unsupported_v3_variant"  # factory hit
    assert p._request_window_async(_v3_meta(POOL_V3B), 150) == "unsupported_v3_variant"  # pool hit
    assert p.prescreen_stats.bootstrap_skipped_unsupported_v3_variant == 2
    assert p.prescreen_stats.bootstrap_jobs_queued == 0 and chain.requests == []
    assert p._bootstrap_queue.qsize() == 0
    assert p._request_window_async(_v3_meta(POOL_V3), 150) == "queued"  # unlisted pools unaffected
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    _close(p)


# ===========================================================================
# 2. base fee at startup
# ===========================================================================
class _GasClient(FakeChain):
    def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
        if method == "eth_gasPrice":
            with self.lock:
                self.calls.append({"method": method, "ref": None, "thread": 0, "sel": ""})
            return {"ok": True, "result": hex(7 * 10**9)}
        return super().call_raw(method, params)


def _gas_calls(c: _GasClient) -> int:
    return sum(1 for x in c.calls if x["method"] == "eth_gasPrice")


@pytest.mark.parametrize("mode", ["audit", "on"])
def test_audit_and_on_fetch_base_fee_immediately_when_unknown(tmp_path, mode):
    c = _GasClient()
    p = _make_pipeline(tmp_path, client=c, prescreen=mode, base_fee_wei=None,
                       local_audit_path=tmp_path / "a.jsonl", market_refs_refresh_interval_seconds=60.0)
    assert p.config.base_fee_wei is None and p._last_market_refs_refresh_monotonic is None
    p._maybe_refresh_market_refs()
    assert _gas_calls(c) == 1 and p.config.base_fee_wei == 7 * 10**9  # no 60 s wait, no MISSING_BASE_FEE window
    p._maybe_refresh_market_refs()
    assert _gas_calls(c) == 1  # and the normal cadence applies afterwards
    _close(p)


def test_off_mode_keeps_the_first_refresh_after_a_full_interval(tmp_path):
    c = _GasClient()
    p = _make_pipeline(tmp_path, client=c, prescreen="off", base_fee_wei=None, local_audit_path=None,
                       market_refs_refresh_interval_seconds=60.0)
    assert p._last_market_refs_refresh_monotonic is not None  # seeded to "now" exactly as before
    p._maybe_refresh_market_refs()
    assert _gas_calls(c) == 0 and p.config.base_fee_wei is None
    p._maybe_refresh_market_refs(now_monotonic=p._last_market_refs_refresh_monotonic + 61.0)
    assert _gas_calls(c) == 1
    p.writer.close()
    p.close()


def test_audit_with_explicit_base_fee_and_price_keeps_pre_change_timing(tmp_path):
    c = _GasClient()
    p = _make_pipeline(tmp_path, client=c, prescreen="audit", local_audit_path=tmp_path / "a.jsonl")
    assert p.config.base_fee_wei == 1_000_000_000 and p._last_market_refs_refresh_monotonic is not None
    p._maybe_refresh_market_refs()
    assert _gas_calls(c) == 0
    _close(p)


# ===========================================================================
# 3. V3 fee() in the batch bootstrap
# ===========================================================================
class FeeChain(ChainModel):
    """ChainModel + a fee() answer per pool: int = answer, None = revert (pool without fee())."""

    def __init__(self, fees: Dict[str, Optional[int]], raw: Optional[Dict[str, bytes]] = None, **kw):
        super().__init__(**kw)
        self.fees = {k.lower(): v for k, v in fees.items()}
        self.raw_fee = {k.lower(): v for k, v in (raw or {}).items()}

    def _v3_field(self, to: str, cd: bytes):
        if "0x" + cd[:4].hex() == SEL_FEE:
            if to.lower() in self.raw_fee:
                return True, self.raw_fee[to.lower()]
            f = self.fees.get(to.lower())
            return (False, b"\x08\xc3\x79\xa0") if f is None else (True, _w(f))
        return super()._v3_field(to, cd)


def _fee_models(**kw) -> Dict[str, V3Model]:
    tick, ticks = _layout("cross_word_positive", 10)
    return {POOL_V3: V3Model(10, tick, ticks), **kw}


def test_fee_override_is_read_applied_and_counted(tmp_path):
    chain = FeeChain({POOL_V3: 1250}, v3=_fee_models())  # registry fee in _v3_meta is 500
    p = _batch_pipeline(tmp_path, chain)
    assert p._request_window_async(_v3_meta(POOL_V3), 150) == "queued"
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    win = p.local_state_store.windows[POOL_V3]
    assert win.initialized and win.fee_pips == 500 and win.onchain_fee_pips == 1250 and win.onchain_fee_attempted
    ps = p.prescreen_stats
    assert (ps.v3_fee_overrides, ps.v3_fee_reads_ok, ps.v3_fee_read_failures) == (1, 1, 0)
    assert len(chain.requests) == 3  # fee() rides in step 1: still three requests
    assert p._local_prescreen_summary()["v3_fee_overrides"] == 1
    _close(p)


def test_fee_equal_to_registry_is_not_an_override(tmp_path):
    chain = FeeChain({POOL_V3: 500}, v3=_fee_models())
    p = _batch_pipeline(tmp_path, chain)
    p._request_window_async(_v3_meta(POOL_V3), 150)
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    ps = p.prescreen_stats
    assert (ps.v3_fee_overrides, ps.v3_fee_reads_ok) == (0, 1)
    assert p.local_state_store.windows[POOL_V3].onchain_fee_pips == 500
    _close(p)


@pytest.mark.parametrize("answer", ["revert", "too_big", "short"])
def test_fee_failure_keeps_registry_fee_and_never_fails_the_window(tmp_path, answer):
    kw: Dict[str, Any] = {"fees": {POOL_V3: None}}
    if answer == "too_big":
        kw = {"fees": {}, "raw": {POOL_V3: _w(1_000_000)}}  # 100% is not a V3 fee
    elif answer == "short":
        kw = {"fees": {}, "raw": {POOL_V3: b"\x01\x02"}}
    chain = FeeChain(v3=_fee_models(), **kw)
    p = _batch_pipeline(tmp_path, chain)
    p._request_window_async(_v3_meta(POOL_V3), 150)
    assert _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])
    win = p.local_state_store.windows[POOL_V3]
    assert win.initialized and win.onchain_fee_pips is None and win.onchain_fee_attempted
    ps = p.prescreen_stats
    assert (ps.v3_fee_overrides, ps.v3_fee_reads_ok, ps.v3_fee_read_failures) == (0, 0, 1)
    assert ps.bootstrap_jobs_failed == 0
    if answer == "revert":  # a reverted fee() sub-call is not mixed into the slot0/tick failure counter
        assert ps.multicall_subcall_failures == 0
    _close(p)


def test_fee_read_is_opt_in_requests_unchanged_otherwise():
    tick, ticks = _layout("cross_word_positive", 10)
    mk = lambda: FeeChain({POOL_V3: 1250}, v3={POOL_V3: V3Model(10, tick, ticks)})  # noqa: E731
    base, chain0 = LocalStateStore(bootstrap_mode="batch"), mk()
    w0 = base.init_v3_window(chain0, POOL_V3, None, 500, hex(100), 100)
    on, chain1 = LocalStateStore(bootstrap_mode="batch", read_v3_fee=True), mk()
    w1 = on.init_v3_window(chain1, POOL_V3, None, 500, hex(100), 100)
    assert w0.initialized and w0.onchain_fee_pips is None and not w0.onchain_fee_attempted
    assert base.multicall_subcalls + 1 == on.multicall_subcalls  # exactly one extra sub-call
    assert len(chain0.requests) == len(chain1.requests) == 3
    assert w1.onchain_fee_pips == 1250
    assert (w0.ticks, w0.sqrt_price_x96, w0.tick, w0.liquidity) == (w1.ticks, w1.sqrt_price_x96, w1.tick, w1.liquidity)
    # legacy bootstrap never reads fee()
    lg, chain2 = LocalStateStore(bootstrap_mode="legacy", read_v3_fee=True), mk()
    lg.init_v3_window(chain2, POOL_V3, None, 500, hex(100), 100)
    assert all(r["sel"] != SEL_FEE for r in chain2.requests)


def _wide_v3_window(tick: int, **kw: Any) -> LocalTickWindow:
    return LocalTickWindow(
        ticks={}, min_observed_tick=tick - 400_000, max_observed_tick=tick + 400_000, tick_spacing=10, fee_pips=500,
        initialized=True, init_reason="OK", sqrt_price_x96=get_sqrt_ratio_at_tick(tick), tick=tick, liquidity=10**24, **kw)


def _state(tick: int):
    from types import SimpleNamespace
    return SimpleNamespace(sqrt_price_x96=get_sqrt_ratio_at_tick(tick), tick=tick, liquidity=10**24,
                           reserve0=None, reserve1=None)


def test_local_quote_uses_onchain_fee_when_present_else_registry_fee():
    meta = dict(_v3_meta(POOL_V3), token0=WETH_ADDR, token1=USDG_ADDR, tickSpacing=10)
    st = _state(-200_000)
    amt = 10**18
    reg = _quote_one_leg(meta, st, {POOL_V3: _wide_v3_window(-200_000)}, WETH_ADDR, amt, None)
    over = _quote_one_leg(meta, st, {POOL_V3: _wide_v3_window(-200_000, onchain_fee_pips=3000)}, WETH_ADDR, amt, None)
    same = _quote_one_leg(meta, st, {POOL_V3: _wide_v3_window(-200_000, onchain_fee_pips=500)}, WETH_ADDR, amt, None)
    assert reg.ok and over.ok and reg.amount_out == same.amount_out
    assert over.amount_out == pytest.approx(reg.amount_out * (1 - 0.003) / (1 - 0.0005), rel=1e-6)
    info: Dict[str, Any] = {}
    _quote_one_leg(meta, st, {POOL_V3: _wide_v3_window(-200_000, onchain_fee_pips=3000)}, WETH_ADDR, amt, None, info)
    assert info["fee_pips"] == 3000
    info = {}
    _quote_one_leg(meta, st, {POOL_V3: _wide_v3_window(-200_000)}, WETH_ADDR, amt, None, info)
    assert info["fee_pips"] == 500  # failure/absent -> registry fee in force


# ===========================================================================
# 4. same-block later swap
# ===========================================================================
def test_later_same_block_swap_positive_and_negative_cases(tmp_path):
    p = _make_pipeline(tmp_path)
    note = p._note_swap_position
    note(POOL_A, 100, 5)   # the signal log itself
    note(POOL_B, 100, 3)   # other pool: EARLIER logIndex in the same block
    assert p.later_same_block_swap(POOL_A, 100, 5) is False  # nothing after the signal log
    assert p.later_same_block_swap(POOL_B, 100, 5) is False  # same block, SMALLER logIndex: already in the state
    note(POOL_B, 100, 9)   # same block, LARGER logIndex -> non-model error
    assert p.later_same_block_swap(POOL_B, 100, 5) is True
    assert p.later_same_block_swap(POOL_B, 100, 9) is False  # strictly greater only
    note(POOL_A, 101, 0)   # next block only
    assert p.later_same_block_swap(POOL_A, 100, 5) is False  # a later BLOCK is not "same block"
    note(POOL_A, 101, 7)
    note(POOL_B, 101, 2)
    assert p.later_same_block_swap(POOL_B, 100, 5) is True  # still found after later-block swaps (history, not just last)
    # unknowns
    assert p.later_same_block_swap(POOL_A, None, 5) is None and p.later_same_block_swap(POOL_A, 100, None) is None
    assert p.later_same_block_swap("0x" + "99" * 20, 100, 5) is False  # pool never seen swapping
    _close(p)


def test_later_swap_history_is_bounded_and_reports_unknown_when_it_no_longer_reaches_back(tmp_path):
    p = _make_pipeline(tmp_path)
    for i in range(p.SWAP_POSITION_HISTORY):
        p._note_swap_position(POOL_A, 200 + i, 0)  # history now starts at block 200 and is full
    assert p.later_same_block_swap(POOL_A, 100, 5) is None  # block 100 fell out of the window: cannot tell
    assert p.later_same_block_swap(POOL_A, 205, 5) is False  # (205, 0) is earlier than logIndex 5
    assert len(p._swap_positions[POOL_A]) == p.SWAP_POSITION_HISTORY
    _close(p)


def test_off_mode_tracks_nothing(tmp_path):
    p = _make_pipeline(tmp_path, prescreen="off", local_audit_path=None)
    p.handle_log(_sync_idx(POOL_A, 100, 1, 20_000_000), 1)
    assert p._swap_positions == {}
    p.writer.close()
    p.close()


def test_audit_row_fields_clean_sync_path(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "quote_signal", lambda **kw: _fake_quote(direction=1))
    p = _make_pipeline(tmp_path)
    p.handle_log(_sync_idx(POOL_A, 100, 4, 20_000_000, "0xa"), 1)
    assert len(p.handle_log(_sync_idx(POOL_B, 100, 6, 21_000_000, "0xb"), 2)) == 1
    _close(p)
    (r,) = _rows(tmp_path / "local_audit.jsonl")
    assert r["signal_block"] == 100 and r["signal_log_index"] == 6
    assert r["later_same_block_swap_cheap"] is False and r["later_same_block_swap_expensive"] is False
    assert is_clean_row(r)
    # V2 legs: fee_pips known (30 bps = 3000 pips), ticks / window ticks not applicable
    assert r["leg_info_point"] == "onchain" and (r["fee_pips_leg1"], r["fee_pips_leg2"]) == (3000, 3000)
    assert r["ticks_crossed_leg1"] is None and r["ticks_crossed_leg2"] is None
    assert r["window_n_ticks_cheap"] is None and r["window_n_ticks_expensive"] is None


def test_audit_row_marks_a_later_same_block_swap_seen_before_the_row_is_written(tmp_path, monkeypatch):
    """Async path: the quote is gated; swaps keep arriving meanwhile; the flags are evaluated when the ROW is written
    (after the quote), not at signal time."""
    import threading
    gate = threading.Event()

    def slow_quote(**kw):
        gate.wait(10)
        return _fake_quote(direction=1)

    monkeypatch.setattr(pm, "quote_signal", slow_quote)
    p = _make_pipeline(tmp_path, async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=16,
                       max_quote_lag_blocks=1000)
    p.handle_log(_sync_idx(POOL_A, 100, 4, 20_000_000, "0xa"), 1)
    p.handle_log(_sync_idx(POOL_B, 100, 6, 21_000_000, "0xb"), 2)  # signal @ (100, 6)
    p.handle_log(_sync_idx(POOL_A, 100, 11, 20_100_000, "0xc"), 3)  # LATER swap in the same block on the cheap pool
    p.handle_log(_sync_idx(POOL_B, 101, 1, 21_000_000, "0xd"), 4)  # and a next-block swap on the other pool
    gate.set()
    assert _wait(lambda: (p.pump_quote_results(), p.stats.quotes_ok >= 1)[1])
    _close(p)
    rows = [r for r in _rows(tmp_path / "local_audit.jsonl") if r["signal_block"] == 100 and r["signal_log_index"] == 6]
    assert len(rows) == 1
    r = rows[0]
    cheap_is_a = r["pool_cheap"] == POOL_A
    assert r["later_same_block_swap_cheap" if cheap_is_a else "later_same_block_swap_expensive"] is True
    assert r["later_same_block_swap_expensive" if cheap_is_a else "later_same_block_swap_cheap"] is False  # next block only
    assert not is_clean_row(r)


# ===========================================================================
# 5. ticks_crossed / fee_pips / n_ticks on the estimate and the row
# ===========================================================================
def test_estimate_reports_ticks_crossed_fee_pips_and_window_tick_counts():
    sig = _signal(cheap=POOL_V3, exp=POOL_V3B)
    t_c, t_e = 0, 0
    meta_c = dict(_v3_meta(POOL_V3), tickSpacing=10)
    meta_e = dict(_v3_meta(POOL_V3B), tickSpacing=10)

    def win(ticks: Dict[int, int], fee_override: Optional[int] = None) -> LocalTickWindow:
        return LocalTickWindow(
            ticks=ticks, min_observed_tick=-5000, max_observed_tick=5000, tick_spacing=10, fee_pips=500, initialized=True,
            init_reason="OK", sqrt_price_x96=2**96, tick=0, liquidity=10**12, onchain_fee_pips=fee_override,
            last_refresh_block=100, pinned_block=100, last_refresh_monotonic_ns=time.monotonic_ns())

    windows = {POOL_V3: win({-60: 10**11, 60: -10**11}, fee_override=3000), POOL_V3B: win({-100: 10**11, 100: -10**11, 200: 5})}
    states = {POOL_V3: _v3_state(POOL_V3, 100, tick=t_c, liquidity=10**12),
              POOL_V3B: _v3_state(POOL_V3B, 100, tick=t_e, liquidity=10**12)}
    r = local_prescreen_estimate(sig, meta_c, meta_e, states, windows, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE,
                                 base_fee_wei=10**9)
    assert r.ok, r.reason
    assert (r.window_n_ticks_cheap, r.window_n_ticks_expensive) == (2, 3)
    assert r.grid_leg_info, "every OK grid point carries its leg info"
    (d, amt), info = next(iter(r.grid_leg_info.items()))
    assert set(info) == {"ticks_crossed_leg1", "ticks_crossed_leg2", "fee_pips_leg1", "fee_pips_leg2"}
    cheap_leg = 1 if d == 1 else 2  # direction 1 runs leg 1 on pool_cheap
    assert info[f"fee_pips_leg{cheap_leg}"] == 3000 and info[f"fee_pips_leg{3 - cheap_leg}"] == 500
    assert all(isinstance(v["ticks_crossed_leg1"], int) and isinstance(v["ticks_crossed_leg2"], int)
               for v in r.grid_leg_info.values())
    # leg_info is opt-in: without it the two-leg quote is identical and records nothing
    kw = dict(tok_quote=USDG_ADDR, tok_base=WETH_ADDR, amount_in=25 * 10**6, pool_meta_cheap=meta_c,
              pool_meta_expensive=meta_e, state_cheap=states[POOL_V3], state_expensive=states[POOL_V3B],
              local_windows=windows, v2_fee_table=FEE_TABLE, tok_quote_decimals=6, direction=1)
    q_plain, _ = local_quote_two_leg(**kw)
    li: Dict[str, Any] = {}
    q_info, _ = local_quote_two_leg(**kw, leg_info=li)
    assert q_plain.ok == q_info.ok and (q_plain.leg1_out, q_plain.leg2_out) == (q_info.leg1_out, q_info.leg2_out)
    assert li["fee_pips_leg1"] == 3000 and li["fee_pips_leg2"] == 500
    # failure -> not-ok result and an untouched out-dict
    li2: Dict[str, Any] = {}
    bad, _ = local_quote_two_leg(**dict(kw, local_windows={}), leg_info=li2)
    assert not bad.ok and li2 == {}


def test_crossing_ticks_are_counted_per_leg():
    meta = dict(_v3_meta(POOL_V3), token0=WETH_ADDR, token1=USDG_ADDR, tickSpacing=10)
    # token0 -> token1 moves the price DOWN; ticks at -20/-40 are crossed by a large enough input
    win = LocalTickWindow(ticks={-20: -10**17, -40: -10**17}, min_observed_tick=-5000, max_observed_tick=5000,
                          tick_spacing=10, fee_pips=500, initialized=True, init_reason="OK",
                          sqrt_price_x96=2**96, tick=0, liquidity=10**18)
    st = _state(0)
    st.liquidity = 10**18
    st.sqrt_price_x96 = 2**96
    info: Dict[str, Any] = {}
    r = _quote_one_leg(meta, st, {POOL_V3: win}, WETH_ADDR, 10**17, None, info)
    assert r.ok and info["ticks_crossed"] == r.ticks_crossed >= 1
    info_small: Dict[str, Any] = {}
    r2 = _quote_one_leg(meta, st, {POOL_V3: win}, WETH_ADDR, 10**10, None, info_small)
    assert r2.ok and info_small["ticks_crossed"] == 0


# ===========================================================================
# 6. analyze_local_audit
# ===========================================================================
def _row(**kw) -> Dict[str, Any]:
    r = {"pool_type": "v3/v3", "is_hooked": False, "local_ok": True, "local_reason": "OK",
         "local_best_net_usd": -1.0, "size_usd": 100.0, "local_latency_ms": 1.0, "onchain_ok": True,
         "onchain_net_usd": -1.0, "delta_gross_bps": 0.5, "delta_gross_usd": 0.005,
         "later_same_block_swap_cheap": False, "later_same_block_swap_expensive": False,
         "local_partial_grid_reason": None,
         "pool_cheap": "0xc1", "pool_expensive": "0xe1", "onchain_block": 1000}
    r.update(kw)
    return r


def _write(path: Path, rows) -> Path:
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return path


def test_g2_uses_clean_rows_and_reports_the_full_sample_as_reference(tmp_path):
    clean = [_row(delta_gross_bps=0.5 + 0.01 * i, delta_gross_usd=0.002) for i in range(100)]
    dirty = [_row(delta_gross_bps=500.0, delta_gross_usd=1.0, later_same_block_swap_cheap=True) for _ in range(10)]
    s = parse_audit_file(_write(tmp_path / "a.jsonl", clean + dirty))["strata"]["ALL"]
    assert s["delta_gross_sample_count"] == 110 and s["delta_gross_clean_sample_count"] == 100
    assert s["delta_rows_with_later_same_block_swap"] == 10
    assert s["delta_gross_clean_bps_p99"] < 3.0 and s["delta_gross_bps_p99"] > 100  # full-sample p99 is dominated by dirt
    assert s["g2_delta_gross_pass"] is True and s["g2_full_sample_pass"] is False
    # a bad CLEAN tail fails G2
    bad = [_row(delta_gross_bps=9.0) for _ in range(5)]
    s2 = parse_audit_file(_write(tmp_path / "b.jsonl", clean + bad))["strata"]["ALL"]
    assert s2["g2_delta_gross_pass"] is False
    # only one leg clean (the other unknown / None) is NOT clean
    r = _row(later_same_block_swap_expensive=None)
    assert not is_clean_row(r) and not is_clean_row(_row(later_same_block_swap_cheap=True)) and is_clean_row(_row())
    s3 = parse_audit_file(_write(tmp_path / "c.jsonl", [r] * 3))["strata"]["ALL"]
    assert s3["delta_gross_clean_sample_count"] == 0 and s3["delta_rows_later_swap_unknown"] == 3


def test_legacy_rows_without_the_flags_give_clean_g2_na_and_never_pass(tmp_path):
    legacy = []
    for _ in range(60):
        r = _row(local_best_net_usd=0.5, onchain_net_usd=0.5)
        r.pop("later_same_block_swap_cheap"), r.pop("later_same_block_swap_expensive")
        legacy.append(r)
    s = parse_audit_file(_write(tmp_path / "l.jsonl", legacy))["strata"]["ALL"]
    assert s["delta_gross_clean_sample_count"] == 0 and s["delta_gross_clean_bps_p99"] is None
    assert s["g2_delta_gross_pass"] is None and s["g2_full_sample_pass"] is True
    assert s["verdict"] == "FAIL"  # an unevaluable gate is not a pass
    md = render_markdown_report(parse_audit_file(_write(tmp_path / "l2.jsonl", legacy)))
    assert "G2 clean p99" in md and "N/A" in md and "按池恒定偏差" in md


def test_recall_is_also_reported_deduplicated_by_block_and_pool_pair(tmp_path):
    pos = dict(local_best_net_usd=0.5, onchain_net_usd=0.5)
    rows = [_row(**pos, onchain_block=7) for _ in range(6)]  # 6 rows, ONE event
    rows += [_row(**pos, onchain_block=8, pool_cheap="0xc2") for _ in range(2)]  # 2 rows, one event
    rows += [_row(onchain_block=9, onchain_net_usd=0.5, local_best_net_usd=-5.0)]  # missed event
    rows += [_row() for _ in range(40)]
    s = parse_audit_file(_write(tmp_path / "d.jsonl", rows))["strata"]["ALL"]
    assert (s["pos_samples_n"], s["pos_recalled_k"]) == (9, 8)
    assert (s["pos_samples_dedup_n"], s["pos_recalled_dedup_k"]) == (3, 2)
    assert s["recall_dedup"] == pytest.approx(2 / 3, abs=1e-4)
    assert s["wilson_95_lower_dedup"] < s["wilson_95_lower"]  # fewer independent samples -> wider interval
    # a key counts as recalled only if EVERY row of it was
    rows2 = [_row(**pos, onchain_block=7), _row(onchain_block=7, onchain_net_usd=0.5, local_best_net_usd=-5.0)]
    s2 = parse_audit_file(_write(tmp_path / "e.jsonl", rows2))["strata"]["ALL"]
    assert (s2["pos_samples_dedup_n"], s2["pos_recalled_dedup_k"]) == (1, 0)


def _leg_row(pool_cheap: str, pool_exp: str, direction: int, e1_bps: float, e2_bps: float, **kw) -> Dict[str, Any]:
    O1, O2 = 10**18, 10**18 + 5 * 10**15
    L1 = O1 * (1 + e1_bps / 1e4)
    L2 = O2 * (1 + e1_bps / 1e4) * (1 + e2_bps / 1e4)
    return _row(pool_cheap=pool_cheap, pool_expensive=pool_exp, onchain_direction=direction,
                local_at_onchain_point_ok=True, onchain_leg1_out=O1, onchain_leg2_out=O2,
                local_at_onchain_leg1_out=L1, local_at_onchain_leg2_out=L2, **kw)


def test_pool_bias_table_attributes_leg_errors_to_the_right_pool_and_flags_over_1bps():
    rows = []
    for i in range(8):  # POOL X is leg 1 (dir 1 -> cheap) with a constant +12.5 bps; leg 2 (Y) is exact
        rows.append(_leg_row("0xx", "0xy", 1, 12.5, 0.0))
    for i in range(5):  # dir 2: leg 1 runs on the EXPENSIVE pool (0xy): +0.2 bps; leg 2 on cheap 0xx: -2 bps
        rows.append(_leg_row("0xx", "0xy", 2, 0.2, -2.0))
    rows.append(_leg_row("0xx", "0xy", 1, 400.0, 0.0, later_same_block_swap_cheap=True))  # dirty: excluded
    rows.append(_row())  # no leg data: ignored
    bias = compute_pool_bias(rows)
    assert bias["basis"] == "clean" and bias["pools_measured"] == 2
    byp = {t["pool"]: t for t in bias["pools"]}
    assert byp["0xx"]["rows"] == 13 and byp["0xy"]["rows"] == 13
    assert byp["0xx"]["median_bps"] == pytest.approx(12.5, abs=0.05)  # 8 x +12.5 vs 5 x -2 -> median +12.5
    assert byp["0xy"]["median_bps"] == pytest.approx(0.0, abs=0.01) and byp["0xy"]["std_bps"] < 0.2
    assert byp["0xx"]["std_bps"] > 5
    assert [t["pool"] for t in bias["flagged"]] == ["0xx"]
    # legacy file (no flags): all rows are used, basis says so
    legacy = [{k: v for k, v in r.items() if not k.startswith("later_")} for r in rows[:8]]
    assert compute_pool_bias(legacy)["basis"] == "all"


def test_pool_bias_is_in_the_report_and_the_json(tmp_path):
    rows = [_leg_row("0xx", "0xy", 1, 12.5, 0.0) for _ in range(5)] + [_row() for _ in range(5)]
    rep = parse_audit_file(_write(tmp_path / "p.jsonl", rows))
    assert rep["pool_bias"]["flagged"][0]["pool"] == "0xx"
    md = render_markdown_report(rep)
    assert "按池恒定偏差" in md and "`0xx`" in md and "12.5" in md
    json.dumps(rep)  # serialisable


def test_unsupported_v3_variant_counts_in_drop_candidates_and_g6_if_dropped(tmp_path):
    v3 = [_row(local_ok=False, local_reason=f"UNSUPPORTED_V3_VARIANT:cheap:{FACTORY_16}", local_best_net_usd=None,
               onchain_net_usd=-0.1, delta_gross_bps=None, delta_gross_usd=None) for _ in range(10)]
    v2 = [_row(local_ok=False, local_reason="UNSUPPORTED_V2_FACTORY:cheap:0xc802:FEE0_NOT_IN_V2_FEE_TABLE",
               local_best_net_usd=None, delta_gross_bps=None, delta_gross_usd=None) for _ in range(10)]
    ok = [_row() for _ in range(80)]  # trusted negatives: dropped
    s = parse_audit_file(_write(tmp_path / "g.jsonl", v3 + v2 + ok))["strata"]["ALL"]
    assert s["drop_candidate_counts"] == {"UNSUPPORTED_V2_FACTORY": 10, "UNSUPPORTED_V3_VARIANT": 10}
    assert s["drop_candidate_rows"] == 20 and s["pass_rate"] == pytest.approx(0.2)  # untrusted still PASS (unchanged G6)
    # R20-LPON-FIX: G6 is judged AFTER dropping the candidates; the old rule is kept as a reference
    assert s["pass_rate_if_drop_candidates_dropped"] == 0.0
    assert s["g6_pass_rate_pass"] is True and s["g6_if_drop_candidates_dropped_pass"] is True
    assert s["g6_legacy_pass_rate_pass"] is False
    md = render_markdown_report(parse_audit_file(_write(tmp_path / "g2.jsonl", v3 + v2 + ok)))
    assert "UNSUPPORTED_V3_VARIANT=10" in md and "同步报价路径下 clean 口径偏宽" in md and "G6 判定口径" in md


def test_old_slot0_rows_are_relabelled_only_for_listed_pools(tmp_path):
    old = "LOCAL_STATE_NOT_INITIALIZED:expensive:SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED"
    rows = [
        _row(local_ok=False, local_reason=old, pool_expensive=POOL_7A35, local_best_net_usd=None),  # listed pool
        _row(local_ok=False, local_reason=old, pool_expensive="0x" + "44" * 20, local_best_net_usd=None),  # unlisted
        _row(local_ok=False, local_reason="LOCAL_STATE_NOT_INITIALIZED:expensive:NO_LOCAL_TICK_WINDOW",
             pool_expensive=POOL_7A35, local_best_net_usd=None),  # a different reason on a listed pool: untouched
        _row(local_ok=False, local_reason=old.replace("expensive", "cheap"), pool_cheap=POOL_7A35,
             local_best_net_usd=None),  # cheap side
    ]
    f = _write(tmp_path / "o.jsonl", rows)
    plain = parse_audit_file(f)
    assert plain["reclassified_unsupported_v3_rows"] == 0 and plain["strata"]["ALL"]["drop_candidate_rows"] == 0
    rep = parse_audit_file(f, unsupported_v3=load_unsupported_v3_variants())
    assert rep["reclassified_unsupported_v3_rows"] == 2
    assert rep["strata"]["ALL"]["drop_candidate_counts"] == {"UNSUPPORTED_V3_VARIANT": 2}
    assert f"UNSUPPORTED_V3_VARIANT:expensive:{POOL_7A35}" in rep["reason_counts"]
    assert "重标" in render_markdown_report(rep)


def test_cli_flag_unsupported_v3_config(tmp_path, capsys):
    from tools.shadow import analyze_local_audit as mod
    old = "LOCAL_STATE_NOT_INITIALIZED:cheap:SLOT0_CALL_FAILED"
    f = _write(tmp_path / "c.jsonl", [_row(local_ok=False, local_reason=old, pool_cheap=POOL_7A35, local_best_net_usd=None)])
    out = tmp_path / "r.json"
    sys.argv = ["analyze", str(f), "--unsupported-v3-config", "--out-json", str(out)]
    assert mod.main() == 0
    assert json.loads(out.read_text(encoding="utf-8"))["reclassified_unsupported_v3_rows"] == 1
    sys.argv = ["analyze", str(f), "--out-json", str(out)]
    assert mod.main() == 0
    assert json.loads(out.read_text(encoding="utf-8"))["reclassified_unsupported_v3_rows"] == 0


def test_runner_has_the_variants_flag_defaulting_to_the_repo_config():
    from tools.shadow.runner import build_parser
    a = build_parser().parse_args(["--registry-file", "a", "--liquidity-state-file", "b", "--out", "c",
                                   "--max-runtime-seconds", "1", "--cu-budget", "1"])
    assert a.unsupported_v3_variants_file == DEFAULT_UNSUPPORTED_V3_VARIANTS_PATH
