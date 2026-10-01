#!/usr/bin/env python3
"""
tools/test_shadow_lqfix.py -- R20-LQFIX zero-network tests for the SQ1 local-quote findings
(analysis/LOCAL_QUOTE_ERRORS_SQ1_CN.md):
  (a) native-ETH (0x0) sentinel normalisation in the V4 leg's token order / zero_for_one;
  (b) V4 actual swapFee (Swap-log fee > slot0 protocolFee+lpFee > registry LP fee), per direction;
  (c) the prescreen evaluates only the on-chain amount grid (no size search) + opt-in direction pruning;
  (d) UNSUPPORTED_V2_FACTORY reason code and the analyze-side drop-candidate layer.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.shadow.local_quote as lq
from tools.radar_full_scanner import ETH_ZERO_ADDR, USDG_ADDR, WETH_ADDR
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick
from tools.shadow.amm_state import PoolStateStore
from tools.shadow.analyze_local_audit import parse_audit_file, render_markdown_report
from tools.shadow.local_quote import (
    _quote_one_leg,
    local_prescreen_estimate,
    local_quote_two_leg,
    quote_leg_v3_v4,
    v4_calculate_swap_fee,
    v4_effective_fee_pips,
    v4_protocol_fee_for_direction,
)
from tools.shadow.local_state import LocalStateStore, LocalTickWindow
from tools.test_local_prescreen_audit import FEE_TABLE, _v2_estimate_inputs, _v2_meta, _v2_state, _signal, POOL_A, POOL_B

TOK_T = "0x" + "77" * 20  # an 18-decimals token paired with native ETH
V4_ID = "0x" + "e5" * 32
V3_POOL = "0x" + "33" * 20

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _wide_window(tick: int, liquidity: int, tick_spacing: int = 10, **kw: Any) -> LocalTickWindow:
    return LocalTickWindow(
        ticks={}, min_observed_tick=tick - 400_000, max_observed_tick=tick + 400_000, tick_spacing=tick_spacing,
        fee_pips=500, initialized=True, init_reason="OK", sqrt_price_x96=get_sqrt_ratio_at_tick(tick), tick=tick,
        liquidity=liquidity, **kw,
    )


def _state(tick: int, liquidity: int, **kw: Any) -> SimpleNamespace:
    return SimpleNamespace(sqrt_price_x96=get_sqrt_ratio_at_tick(tick), tick=tick, liquidity=liquidity,
                           reserve0=None, reserve1=None, **kw)


def _v4_meta(token0: str, token1: str, fee: int = 500) -> Dict[str, Any]:
    return {"pool": V4_ID, "token0": token0, "token1": token1, "fee": fee, "tickSpacing": 10,
            "hooks": "0x" + "00" * 20, "is_v3": False, "is_v4": True}


# ---------------------------------------------------------------------------
# (a) native ETH sentinel
# ---------------------------------------------------------------------------
# Hand-computed sample from the SQ1 report (v2/v4 row, pool_expensive=0x4042d6c3.., dir=2):
# size 9210572740319906 wei (0.0092 ETH); on-chain leg1_out 2.815e21 (price 3.056e5 token/ETH);
# the buggy local output was 2.893e10 == the reverse trade (9.2106e15 / 3.056e5 = 3.01e10).
SIZE_WEI = 9210572740319906
TICK_3056E5 = 126_306  # 1.0001**126306 ~= 3.056e5
HUGE_L = 10**30        # price impact of a 0.0092 ETH trade is ~0


def test_native_eth_weth_in_is_zero_for_one_and_matches_onchain_magnitude():
    meta = _v4_meta(ETH_ZERO_ADDR, TOK_T)
    win = {V4_ID: _wide_window(TICK_3056E5, HUGE_L)}
    st = _state(TICK_3056E5, HUGE_L)
    r = _quote_one_leg(meta, st, win, WETH_ADDR, SIZE_WEI, None)
    assert r.ok, r.reason
    # on-chain leg1_out was 2.815e21; 9.2106e15 * 3.056e5 * (1 - 0.05%) ~= 2.8148e21
    assert 2.78e21 < r.amount_out < 2.85e21
    expected = SIZE_WEI * (1.0001 ** TICK_3056E5) * (1 - 500 / 1e6)
    assert r.amount_out == pytest.approx(expected, rel=1e-6)


def test_native_eth_the_old_inverted_result_is_the_reverse_trade():
    """What the bug computed: WETH treated as token1 input => the reverse trade, ~1e-11 of the
    right answer (SQ1: 2.893e10 vs 2.815e21; reverse theoretical 3.0e10). Passing the TOKEN as
    input is exactly that reverse trade and must stay ~3.0e10."""
    meta = _v4_meta(ETH_ZERO_ADDR, TOK_T)
    win = {V4_ID: _wide_window(TICK_3056E5, HUGE_L)}
    st = _state(TICK_3056E5, HUGE_L)
    rev = _quote_one_leg(meta, st, win, TOK_T, SIZE_WEI, None)
    assert rev.ok
    assert 2.9e10 < rev.amount_out < 3.1e10
    fwd = _quote_one_leg(meta, st, win, WETH_ADDR, SIZE_WEI, None)
    assert fwd.amount_out > rev.amount_out * 1e10


def test_native_eth_pool_equals_weth_token0_pool_exactly():
    win = {V4_ID: _wide_window(TICK_3056E5, 10**22)}
    st = _state(TICK_3056E5, 10**22)
    for tok_in, amt in ((WETH_ADDR, SIZE_WEI), (TOK_T, 10**21)):
        a = _quote_one_leg(_v4_meta(ETH_ZERO_ADDR, TOK_T), st, win, tok_in, amt, None)
        b = _quote_one_leg(_v4_meta(WETH_ADDR, TOK_T), st, win, tok_in, amt, None)
        c = _quote_one_leg(_v4_meta(ETH_ZERO_ADDR.upper().replace("0X", "0x"), TOK_T), st, win, tok_in.upper().replace("0X", "0x"), amt, None)
        assert a.ok and a.amount_out == b.amount_out == c.amount_out


def test_native_eth_two_leg_weth_quote_through_native_pool_then_v3():
    """tok_quote=WETH: leg 1 = native-ETH V4 pool (WETH -> T), leg 2 = V3 pool (T -> WETH)."""
    meta_v4 = _v4_meta(ETH_ZERO_ADDR, TOK_T)
    meta_v3 = {"pool": V3_POOL, "token0": TOK_T, "token1": WETH_ADDR, "fee": 500, "is_v3": True, "is_v4": False,
               "tickSpacing": 10}
    t_v3 = -TICK_3056E5  # T token0, WETH token1: WETH per T = 1/3.056e5
    windows = {V4_ID: _wide_window(TICK_3056E5, HUGE_L), V3_POOL: _wide_window(t_v3, HUGE_L)}
    q, _ = local_quote_two_leg(
        tok_quote=WETH_ADDR, tok_base=TOK_T, amount_in=SIZE_WEI, pool_meta_cheap=meta_v4, pool_meta_expensive=meta_v3,
        state_cheap=_state(TICK_3056E5, HUGE_L), state_expensive=_state(t_v3, HUGE_L), local_windows=windows,
        tok_quote_decimals=18, direction=1,
    )
    assert q.ok, q.reason
    assert 2.78e21 < q.leg1_out < 2.85e21
    # same price both sides, 2 x 0.05% fee => round trip ~ 0.9990 of input
    assert q.leg2_out == pytest.approx(SIZE_WEI * (1 - 0.0005) ** 2, rel=1e-4)


# ---------------------------------------------------------------------------
# (b) V4 swapFee
# ---------------------------------------------------------------------------
def test_protocol_fee_direction_bits_and_combination():
    pf = (700 << 12) | 300  # oneForZero 700 pips (high 12 bits), zeroForOne 300 pips (low 12 bits)
    assert v4_protocol_fee_for_direction(pf, True) == 300
    assert v4_protocol_fee_for_direction(pf, False) == 700
    # v4-core ProtocolFeeLibrary.calculateSwapFee: p + l - floor(p*l/1e6)
    assert v4_calculate_swap_fee(1000, 500) == 1500  # 1000*500/1e6 floors to 0
    assert v4_calculate_swap_fee(1000, 3000) == 1000 + 3000 - 3
    assert v4_calculate_swap_fee(0, 3000) == 3000  # Pool.swap: protocolFee == 0 -> plain lpFee
    assert v4_calculate_swap_fee(1000, 0) == 1000


# (protocolFee pips, SQ1 constant deviation bps) for the audit's constant-bias V4 pools
SQ1_V4_POOLS = [(1000, 10.0), (125, 1.25), (115, 1.15), (52, 0.52), (25, 0.25), (21, 0.21)]
LP_FEE = 500  # registry LP fee tier used for the synthetic pools


def _bps(a: int, b: int) -> float:
    return abs(a - b) / b * 1e4


@pytest.mark.parametrize("pf,expected_bias_bps", SQ1_V4_POOLS)
def test_v4_protocol_fee_bias_is_removed_via_slot0(pf, expected_bias_bps):
    tick, liq = 200_000, 10**32
    st = _state(tick, liq)
    meta = _v4_meta(TOK_T, USDG_ADDR, fee=LP_FEE)
    amount = 25 * 10**18
    truth_fee = v4_calculate_swap_fee(pf, LP_FEE)
    truth = quote_leg_v3_v4(st.sqrt_price_x96, tick, liq, truth_fee, 10, _wide_window(tick, liq), True, amount).amount_out

    # before: registry LP fee only (the pre-fix local) shows the SQ1 constant bias
    old = _quote_one_leg(meta, st, {V4_ID: _wide_window(tick, liq)}, TOK_T, amount, None)
    assert old.ok and _bps(old.amount_out, truth) == pytest.approx(expected_bias_bps, rel=0.06, abs=0.03)

    # after: slot0 protocolFee/lpFee on the window (both directions carry the same 12-bit fee)
    win = _wide_window(tick, liq, v4_protocol_fee=(pf << 12) | pf, v4_lp_fee=LP_FEE)
    new = _quote_one_leg(meta, st, {V4_ID: win}, TOK_T, amount, None)
    assert new.ok and new.amount_out == truth  # wei-exact => 0 bps
    assert _bps(new.amount_out, truth) < 0.05


@pytest.mark.parametrize("pf,expected_bias_bps", SQ1_V4_POOLS)
def test_v4_protocol_fee_bias_is_removed_via_swap_log_fee(pf, expected_bias_bps):
    tick, liq = 200_000, 10**32
    meta = _v4_meta(TOK_T, USDG_ADDR, fee=LP_FEE)
    truth_fee = v4_calculate_swap_fee(pf, LP_FEE)
    st = _state(tick, liq, v4_swap_fee_zfo=truth_fee, v4_swap_fee_ofz=truth_fee)
    amount = 25 * 10**18
    truth = quote_leg_v3_v4(st.sqrt_price_x96, tick, liq, truth_fee, 10, _wide_window(tick, liq), True, amount).amount_out
    new = _quote_one_leg(meta, st, {V4_ID: _wide_window(tick, liq)}, TOK_T, amount, None)
    assert new.amount_out == truth


def test_v4_fee_is_direction_specific_and_swap_log_beats_slot0():
    tick, liq = 200_000, 10**32
    meta = _v4_meta(TOK_T, USDG_ADDR, fee=500)
    win = _wide_window(tick, liq, v4_protocol_fee=(0 << 12) | 1000, v4_lp_fee=500)  # zfo 1000, ofz 0
    st = SimpleNamespace(v4_swap_fee_zfo=None, v4_swap_fee_ofz=None)
    assert v4_effective_fee_pips(meta, st, win, True) == (1500, "SLOT0")
    assert v4_effective_fee_pips(meta, st, win, False) == (500, "SLOT0")
    st2 = SimpleNamespace(v4_swap_fee_zfo=1234, v4_swap_fee_ofz=None)
    assert v4_effective_fee_pips(meta, st2, win, True) == (1234, "SWAP_LOG")  # log beats slot0
    assert v4_effective_fee_pips(meta, st2, win, False) == (500, "SLOT0")      # other direction: slot0
    assert v4_effective_fee_pips(meta, st, None, True) == (500, "REGISTRY")    # nothing else: registry LP fee


def test_v4_dynamic_fee_flag_without_actual_fee_fails_instead_of_garbage():
    meta = _v4_meta(TOK_T, USDG_ADDR, fee=0x800000)
    assert v4_effective_fee_pips(meta, SimpleNamespace(), None, True) == (None, "REGISTRY")
    tick, liq = 200_000, 10**32
    r = _quote_one_leg(meta, _state(tick, liq), {V4_ID: _wide_window(tick, liq)}, TOK_T, 10**18, None)
    assert not r.ok and r.reason == "V4_DYNAMIC_FEE_UNRESOLVED"
    # ...but with the real fee from slot0 it quotes
    win = _wide_window(tick, liq, v4_protocol_fee=0, v4_lp_fee=3000)
    assert _quote_one_leg(meta, _state(tick, liq), {V4_ID: win}, TOK_T, 10**18, None).ok


V4_SWAP_TOPIC = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
V4_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"


def _v4_swap_log(amount0: int, amount1: int, fee: int, log_index: int, block: int = 100) -> dict:
    def i256(v: int) -> bytes:
        return v.to_bytes(32, "big", signed=True)
    data = i256(amount0) + i256(amount1) + (2**96).to_bytes(32, "big") + (10**18).to_bytes(32, "big") + i256(0) + fee.to_bytes(32, "big")
    return {"address": V4_MANAGER, "topics": [V4_SWAP_TOPIC, V4_ID, "0x" + "00" * 12 + "ab" * 20],
            "data": "0x" + data.hex(), "blockNumber": hex(block), "transactionHash": "0x" + "33" * 32,
            "logIndex": hex(log_index)}


def test_state_store_keeps_swap_log_fee_per_direction_and_carries_it_forward():
    wl = {V4_ID: {"token0": TOK_T, "token1": USDG_ADDR, "fee": 500, "tickSpacing": 10, "hooks": "0x" + "00" * 20,
                  "is_v3": False, "is_v4": True, "usd_volume": 1.0}}
    store = PoolStateStore(wl)
    # swapper pays token0 (amount0 < 0) => zeroForOne, swapFee 1499
    s1 = store.update_from_log(_v4_swap_log(-10**18, 10**18, 1499, 0), received_monotonic_ns=1)
    assert s1.v4_swap_fee_zfo == 1499 and s1.v4_swap_fee_ofz is None
    # swapper pays token1 (amount1 < 0) => oneForZero, swapFee 500; the zfo value is carried forward
    s2 = store.update_from_log(_v4_swap_log(10**18, -10**18, 500, 1), received_monotonic_ns=2)
    assert s2.v4_swap_fee_zfo == 1499 and s2.v4_swap_fee_ofz == 500
    # a later zfo swap updates only zfo
    s3 = store.update_from_log(_v4_swap_log(-10**18, 10**18, 1600, 2), received_monotonic_ns=3)
    assert s3.v4_swap_fee_zfo == 1600 and s3.v4_swap_fee_ofz == 500


def test_init_v4_window_reads_slot0_protocol_and_lp_fee(monkeypatch):
    sqrt = get_sqrt_ratio_at_tick(1000)
    pf = (321 << 12) | 123
    lp = 2500
    slot0 = sqrt | ((1000 & 0xFFFFFF) << 160) | (pf << 184) | (lp << 208)
    store = LocalStateStore(half_width_words=1)
    calls = {"n": 0}

    def fake_raw(client, mgr, slot, block_ref):
        calls["n"] += 1
        return ("0x%064x" % slot0), None

    monkeypatch.setattr(store, "_extsload_raw", fake_raw)
    monkeypatch.setattr(store, "_extsload", lambda *a, **k: "0x%064x" % (10**18))
    monkeypatch.setattr(store, "_scan_v4_bitmap", lambda *a, **k: ({}, -10_000, 10_000, 0))
    win = store.init_v4_window(None, V4_ID, V4_MANAGER, 10, 500, block_ref="latest", current_block=1)
    assert win.initialized and win.v4_protocol_fee == pf and win.v4_lp_fee == lp
    assert v4_calculate_swap_fee(v4_protocol_fee_for_direction(win.v4_protocol_fee, True), win.v4_lp_fee) \
        == 123 + 2500 - (123 * 2500) // 1_000_000


def test_v3_leg_is_unchanged_by_the_fee_work():
    """V3 math stays wei-exact: a V3 leg still uses the registry fee verbatim."""
    tick, liq = 100_000, 10**22
    meta = {"pool": V3_POOL, "token0": TOK_T, "token1": USDG_ADDR, "fee": 3000, "is_v3": True, "is_v4": False,
            "tickSpacing": 60}
    st = _state(tick, liq)
    win = _wide_window(tick, liq, tick_spacing=60)
    got = _quote_one_leg(meta, st, {V3_POOL: win}, TOK_T, 10**18, None)
    ref = quote_leg_v3_v4(st.sqrt_price_x96, tick, liq, 3000, 60, win, True, 10**18)
    assert got.ok and got.amount_out == ref.amount_out


# ---------------------------------------------------------------------------
# (c) no size search: grid only, + opt-in direction pruning
# ---------------------------------------------------------------------------
class _CallCounter:
    def __init__(self, monkeypatch):
        self.calls = []
        self.orig = lq.local_quote_two_leg
        monkeypatch.setattr(lq, "local_quote_two_leg", self)

    def __call__(self, *a, **kw):
        self.calls.append((kw["direction"], kw["amount_in"]))
        return self.orig(*a, **kw)


def _estimate(prune=None, **kw):
    sig, mc, me, states = _v2_estimate_inputs()
    extra = {} if prune is None else {"prune_directions": prune}
    return local_prescreen_estimate(sig, mc, me, states, {}, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE,
                                    base_fee_wei=10**9, **extra, **kw)


def test_prescreen_evaluates_only_grid_points_no_size_search(monkeypatch):
    cnt = _CallCounter(monkeypatch)
    res = _estimate(flashloan_cap_wei_by_asset={"USDG": 48_000_000 * 10**6})
    assert res.ok
    grid_sizes = {a for (_d, a) in res.grid_evals}
    assert {a for (_d, a) in cnt.calls} == grid_sizes  # no off-grid probe (the old search tried $-millions sizes)
    assert len(cnt.calls) == 2 * len(grid_sizes)  # both directions x grid points, once each
    assert res.best_size in grid_sizes


def test_prescreen_prune_off_by_default_is_identical_to_explicit_false():
    a, b = _estimate(), _estimate(prune=False)
    for f in ("ok", "best_dir", "best_size", "best_gross", "dir1_gross", "dir2_gross", "grid_evals"):
        assert getattr(a, f) == getattr(b, f), f
    assert a.dir1_ok and a.dir2_ok


def test_prescreen_prune_skips_the_losing_direction_only_when_asked(monkeypatch):
    full = _estimate()
    cnt = _CallCounter(monkeypatch)
    pruned = _estimate(prune=True)
    n_grid = len({a for (_d, a) in pruned.grid_evals})
    assert len(cnt.calls) == n_grid  # exactly one direction was evaluated
    evaluated = {d for (d, _a) in cnt.calls}
    assert evaluated == {full.best_dir}
    assert pruned.best_dir == full.best_dir and pruned.best_gross == full.best_gross
    other = 2 if full.best_dir == 1 else 1
    assert all(v[3] == "DIRECTION_PRUNED_BY_MID" for (d, _a), v in pruned.grid_evals.items() if d == other)


# ---------------------------------------------------------------------------
# (d) UNSUPPORTED_V2_FACTORY + analyze drop-candidate layer
# ---------------------------------------------------------------------------
def test_unsupported_v2_factory_reason_for_fee0_factory_not_in_table():
    sig, mc, me, states = _v2_estimate_inputs()
    solidly = dict(me, factory="0xc802a440" + "00" * 16, fee=0)
    r = local_prescreen_estimate(sig, mc, solidly, states, {}, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE,
                                 base_fee_wei=10**9)
    assert not r.ok and r.reason.startswith("UNSUPPORTED_V2_FACTORY:expensive:0xc802a440")
    assert lq.is_drop_candidate_reason(r.reason)
    # takes priority over an UNVERIFIED_V2_FEE on the other side
    r2 = local_prescreen_estimate(sig, dict(mc, factory="0xunknown", fee=30), solidly, states, {},
                                  eth_price_usd=2700.0, v2_fee_table=FEE_TABLE, base_fee_wei=10**9)
    assert r2.reason.startswith("UNSUPPORTED_V2_FACTORY:expensive")


def test_existing_v2_reason_strings_are_unchanged():
    sig, mc, me, states = _v2_estimate_inputs()
    # fee 30 but factory not in the table -> still the old UNVERIFIED_V2_FEE
    r = local_prescreen_estimate(sig, mc, me, states, {}, eth_price_usd=2700.0, v2_fee_table={}, base_fee_wei=10**9)
    assert r.reason.startswith("UNVERIFIED_V2_FEE:cheap")
    assert not lq.is_drop_candidate_reason(r.reason)
    hooked = {"pool": V4_ID, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 500, "tickSpacing": 10,
              "hooks": "0x" + "12" * 20, "is_v3": False, "is_v4": True}
    r = local_prescreen_estimate(sig, hooked, me, states, {}, eth_price_usd=2700.0, v2_fee_table=FEE_TABLE,
                                 base_fee_wei=10**9)
    assert r.reason == "V4_HOOKS_NONZERO:cheap" and lq.is_drop_candidate_reason(r.reason)


def _row(**kw):
    r = {"signal_key": "k", "pool_type": "v2/v3", "is_hooked": False, "local_ok": False, "local_reason": "X",
         "onchain_ok": False, "local_latency_ms": 0.1, "local_partial_grid_reason": None}
    r.update(kw)
    return r


def test_analyze_reports_drop_candidates_without_changing_pass_rate(tmp_path):
    rows = [
        _row(local_reason="UNSUPPORTED_V2_FACTORY:cheap:0xc802:FEE0_NOT_IN_V2_FEE_TABLE"),
        _row(local_reason="UNSUPPORTED_V2_FACTORY:expensive:0xc802:FEE0_NOT_IN_V2_FEE_TABLE", onchain_ok=True,
             onchain_net_usd=0.5),
        _row(local_reason="V4_HOOKS_NONZERO:cheap", is_hooked=True, pool_type="v4/v3"),
        _row(local_reason="UNVERIFIED_V2_FEE:cheap:x"),
        _row(local_ok=True, local_best_net_usd=-1.0, size_usd=25.0),
    ]
    f = tmp_path / "a.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    rep = parse_audit_file(f)
    s = rep["strata"]["ALL"]
    assert s["drop_candidate_counts"] == {"UNSUPPORTED_V2_FACTORY": 2, "V4_HOOKS_NONZERO": 1}
    assert s["drop_candidate_rows"] == 3 and s["drop_candidate_onchain_positive_rows"] == 1
    assert s["local_pass_count"] == 4 and s["pass_rate"] == pytest.approx(0.8)  # untrusted still PASS (unchanged)
    # R20-LPON-FIX2: the "if dropped" rate is the on-mode rule's: hooked-V4 rows are NOT dropped under the default
    # --hooked-policy pass (2 passes of 5: the hooked row and the UNVERIFIED_V2_FEE row) ...
    assert s["pass_rate_if_drop_candidates_dropped"] == pytest.approx(0.4)
    # ... and are dropped under policy drop
    s_drop = parse_audit_file(f, hooked_policy="drop")["strata"]["ALL"]
    assert s_drop["pass_rate_if_drop_candidates_dropped"] == pytest.approx(0.2)
    md = render_markdown_report(rep)
    assert "丢弃候选层" in md and "UNSUPPORTED_V2_FACTORY=2" in md
