#!/usr/bin/env python3
"""
tools/test_shadow_local_batch.py -- R20-LBATCH zero-network tests for the batched local-window
bootstrap (Multicall3.aggregate3 for V3, extsload(bytes32[]) for V4) in tools/shadow/local_state.py
and its wiring in tools/shadow/pipeline.py / runner.py.

The core check is OLD-vs-NEW EQUIVALENCE: one in-process fake chain (ChainModel) answers BOTH the
legacy one-call-per-field requests and the batched requests from the same underlying pool state; the
two bootstrap paths must produce the same window (ticks, liquidityNet, sqrtPrice, tick, liquidity,
tick range, V4 fee fields, init_reason). The fake chain's own aggregate3 / bytes32[] codec is written
independently of the module's (and cross-checked against eth_abi when it is installed).
"""
from __future__ import annotations

import random
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow import local_state as ls
from tools.shadow.local_state import (
    DEFAULT_MULTICALL_MAX_SUBCALLS,
    MULTICALL3_ADDRESS,
    SEL_AGGREGATE3,
    SEL_EXTSLOAD,
    SEL_EXTSLOAD_ARRAY,
    SEL_LIQUIDITY,
    SEL_SLOT0,
    SEL_TICK_BITMAP,
    SEL_TICK_SPACING,
    SEL_TICKS,
    V4_POOLS_BASE_SLOT,
    V4_TICK_BITMAP_OFFSET,
    V4_TICKS_OFFSET,
    LocalStateStore,
    _keccak256,
)
from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
from tools.shadow.pipeline import PipelineConfig, SignalPipeline, _HotPoolQueue
from tools.shadow.runner import build_parser
from tools.test_local_prescreen_audit import (
    POOL_V3,
    POOL_V3B,
    POOL_V3C,
    V4_ID,
    _close,
    _make_pipeline,
    _v3_state,
    _pump_until,
    _v3_meta,
    _v4_meta,
)

MASK = (1 << 256) - 1
PM = V4_POOL_MANAGER_ADDRESS.lower()
MC3 = MULTICALL3_ADDRESS.lower()
BLOCK = 100
BLOCK_REF = hex(BLOCK)


def _w(v: int) -> bytes:
    return (v & MASK).to_bytes(32, "big")


def _pad(b: bytes) -> bytes:
    return b + b"\x00" * ((-len(b)) % 32)


# ---------------------------------------------------------------------------
# independent fake chain
# ---------------------------------------------------------------------------
class V3Model:
    def __init__(self, spacing: int, tick: int, ticks: Dict[int, Tuple[int, int]], liquidity: int = 10**18,
                 sqrt: int = 79228162514264337593543950336, phantom: Tuple[int, ...] = ()):
        self.spacing, self.tick, self.liquidity, self.sqrt = spacing, tick, liquidity, sqrt
        self.ticks = dict(ticks)  # raw tick -> (liquidityGross, liquidityNet)
        self.phantom = tuple(phantom)  # raw ticks flagged in the bitmap but with an all-zero ticks() struct
        self.bitmap: Dict[int, int] = {}
        for raw in list(self.ticks) + list(self.phantom):
            idx = raw // spacing
            assert idx * spacing == raw
            self.bitmap[idx >> 8] = self.bitmap.get(idx >> 8, 0) | (1 << (idx & 255))


class V4Model:
    def __init__(self, pool_id: str, spacing: int, tick: int, ticks: Dict[int, Tuple[int, int]],
                 liquidity: int = 10**18, sqrt: int = 79228162514264337593543950336,
                 protocol_fee: int = 0x00300200 & 0xFFFFFF, lp_fee: int = 3000, phantom: Tuple[int, ...] = ()):
        self.pool_id, self.spacing, self.tick = pool_id, spacing, tick
        self.storage: Dict[bytes, bytes] = {}
        state = int.from_bytes(_keccak256(bytes.fromhex(pool_id[2:]) + _w(V4_POOLS_BASE_SLOT)), "big")
        self.state_slot = state.to_bytes(32, "big")
        slot0 = sqrt | ((tick & 0xFFFFFF) << 160) | (protocol_fee << 184) | (lp_fee << 208)
        self.storage[self.state_slot] = _w(slot0)
        self.storage[(state + 3).to_bytes(32, "big")] = _w(liquidity)
        tbase = (state + V4_TICKS_OFFSET).to_bytes(32, "big")
        bbase = (state + V4_TICK_BITMAP_OFFSET).to_bytes(32, "big")
        words: Dict[int, int] = {}
        for raw, (gross, net) in ticks.items():
            idx = raw // spacing
            assert idx * spacing == raw
            words[idx >> 8] = words.get(idx >> 8, 0) | (1 << (idx & 255))
            val = gross | ((net & ((1 << 128) - 1)) << 128)
            self.storage[_keccak256(_w(raw) + tbase)] = _w(val)
        for raw in phantom:
            idx = raw // spacing
            words[idx >> 8] = words.get(idx >> 8, 0) | (1 << (idx & 255))
        for wd, bits in words.items():
            self.storage[_keccak256(_w(wd) + bbase)] = _w(bits)


class ChainModel:
    """call_raw(method, params) JSON-RPC fake. Records every request as
    {to, sel, ref, nsub, n}. Failure injection:
      sub_fail(kind, arg)  -> True: that single field fails (legacy: RPC error; aggregate3 sub-call:
                              success=false). kind in ts|slot0|liq|bitmap|tick.
      req_fail(n, to, sel) -> error string: the n-th request (1-based) fails as a whole."""

    def __init__(self, v3: Optional[Dict[str, V3Model]] = None, v4: Optional[Dict[str, V4Model]] = None,
                 sub_fail: Optional[Callable[[str, int], bool]] = None,
                 req_fail: Optional[Callable[[int, str, str], Optional[str]]] = None,
                 on_request: Optional[Callable[[Dict[str, Any]], None]] = None):
        self.v3 = {k.lower(): m for k, m in (v3 or {}).items()}
        self.v4 = {m.pool_id.lower(): m for m in (v4 or {}).values()}
        self.sub_fail, self.req_fail, self.on_request = sub_fail, req_fail, on_request
        self.requests: List[Dict[str, Any]] = []
        self.lock = threading.Lock()

    # --- v3 field reads: returns (success, returndata)
    def _v3_field(self, to: str, cd: bytes) -> Tuple[bool, bytes]:
        m = self.v3.get(to.lower())
        if m is None:
            return False, b""
        sel, arg = "0x" + cd[:4].hex(), (int.from_bytes(cd[4:36], "big") if len(cd) >= 36 else 0)
        s_arg = arg - (1 << 256) if arg >= (1 << 255) else arg
        if sel == SEL_TICK_SPACING:
            kind, out = "ts", _w(m.spacing)
        elif sel == SEL_SLOT0:
            kind, out = "slot0", _w(m.sqrt) + _w(m.tick) + b"\x00" * 32 * 5
        elif sel == SEL_LIQUIDITY:
            kind, out = "liq", _w(m.liquidity)
        elif sel == SEL_TICK_BITMAP:
            kind, out = "bitmap", _w(m.bitmap.get(s_arg, 0))
        elif sel == SEL_TICKS:
            kind = "tick"
            gross, net = m.ticks.get(s_arg, (0, 0))
            out = _w(gross) + _w(net) + b"\x00" * 32 * 6
        else:
            return False, b""
        if self.sub_fail is not None and self.sub_fail(kind, s_arg if kind in ("bitmap", "tick") else 0):
            return False, b"\x08\xc3\x79\xa0"
        return True, out

    def _aggregate3(self, data: bytes) -> bytes:
        arr = int.from_bytes(data[0:32], "big")
        n = int.from_bytes(data[arr:arr + 32], "big")
        base = arr + 32
        results: List[Tuple[bool, bytes]] = []
        for i in range(n):
            t = base + int.from_bytes(data[base + 32 * i:base + 32 * i + 32], "big")
            target = "0x" + data[t + 12:t + 32].hex()
            assert int.from_bytes(data[t + 32:t + 64], "big") == 1  # allowFailure
            bo = t + int.from_bytes(data[t + 64:t + 96], "big")
            ln = int.from_bytes(data[bo:bo + 32], "big")
            results.append(self._v3_field(target, data[bo + 32:bo + 32 + ln]))
        self._last_nsub = n
        encoded: List[bytes] = []
        for ok, rd in results:
            encoded.append(_w(1 if ok else 0) + _w(0x40) + _w(len(rd)) + _pad(rd))
        offs, cur = [], 32 * n
        for e in encoded:
            offs.append(cur)
            cur += len(e)
        return _w(0x20) + _w(n) + b"".join(_w(o) for o in offs) + b"".join(encoded)

    def _extsload(self, data_hex: str) -> bytes:
        sel, body = "0x" + data_hex[2:10], bytes.fromhex(data_hex[10:])
        if sel == SEL_EXTSLOAD:
            self._last_nsub = 1
            return self._slot(body[0:32])
        assert sel == SEL_EXTSLOAD_ARRAY
        off = int.from_bytes(body[0:32], "big")
        n = int.from_bytes(body[off:off + 32], "big")
        self._last_nsub = n
        words = [self._slot(body[off + 32 + 32 * i:off + 64 + 32 * i]) for i in range(n)]
        return _w(0x20) + _w(n) + b"".join(words)

    def _slot(self, slot: bytes) -> bytes:
        for m in self.v4.values():
            if slot in m.storage:
                return m.storage[slot]
        return b"\x00" * 32

    def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
        assert method == "eth_call"
        tx, ref = params
        to, data = tx["to"].lower(), tx["data"]
        with self.lock:
            rec = {"to": to, "sel": data[:10], "ref": ref, "nsub": 1, "n": len(self.requests) + 1}
            self.requests.append(rec)
        if self.on_request is not None:
            self.on_request(rec)
        if self.req_fail is not None:
            err = self.req_fail(rec["n"], to, data[:10])
            if err:
                return {"ok": False, "error": err}
        if to == MC3:
            assert data[:10] == SEL_AGGREGATE3
            out = self._aggregate3(bytes.fromhex(data[10:]))
            rec["nsub"] = self._last_nsub
            return {"ok": True, "result": "0x" + out.hex()}
        if to == PM:
            out = self._extsload(data)
            rec["nsub"] = self._last_nsub
            return {"ok": True, "result": "0x" + out.hex()}
        ok, rd = self._v3_field(to, bytes.fromhex(data[2:]))
        if not ok:
            return {"ok": False, "error": "execution reverted"}
        return {"ok": True, "result": "0x" + rd.hex()}


# ---------------------------------------------------------------------------
# scenarios
# ---------------------------------------------------------------------------
SPACINGS = (1, 10, 60, 200)
POOL_ADDR = "0x" + "ab" * 20


def _layout(name: str, s: int) -> Tuple[int, Dict[int, Tuple[int, int]]]:
    """(current raw tick, {raw tick: (gross, net)}) for a layout, all raw ticks multiples of s."""
    def ticks(idxs: List[int]) -> Dict[int, Tuple[int, int]]:
        out = {}
        for k, i in enumerate(idxs):
            net = (k + 1) * 10**15 * (1 if k % 2 == 0 else -1)
            out[i * s] = (abs(net) + 7, net)
        return out
    if name == "cross_word_positive":  # center word 0 at bit 255; ticks straddle words 0/1 and reach word 7
        return 255 * s + 3, ticks([-1, 0, 255, 256, 257, 700, 2000])
    if name == "negative":  # all negative; includes word-boundary indexes -256 / -257 / -1
        return -(256 * 5 + 7) * s - 1, ticks([-1500, -1281, -1280, -257, -256, -255, -1])
    if name == "word_boundary_neg":  # current index exactly -256 (word -1 bit 0)
        return -256 * s, ticks([-2100, -512, -256, -255, 0, 1, 2047])
    if name == "word_boundary_pos":  # current index exactly 256 (word 1 bit 0)
        return 256 * s + (s - 1 if s > 1 else 0), ticks([-1700, 255, 256, 511, 512, 2300])
    if name == "empty":
        return 42 * s, {}
    raise AssertionError(name)


LAYOUTS = ("cross_word_positive", "negative", "word_boundary_neg", "word_boundary_pos", "empty")


def _win_view(w: Any) -> Dict[str, Any]:
    return {
        "ticks": dict(w.ticks), "min": w.min_observed_tick, "max": w.max_observed_tick,
        "spacing": w.tick_spacing, "fee": w.fee_pips, "initialized": w.initialized, "reason": w.init_reason,
        "sqrt": w.sqrt_price_x96, "tick": w.tick, "liq": w.liquidity, "pinned": w.pinned_block,
        "last_block": w.last_refresh_block, "v4pf": w.v4_protocol_fee, "v4lp": w.v4_lp_fee,
    }


def _run_v3(model: V3Model, mode: str, spacing_known: bool = False, max_sub: int = DEFAULT_MULTICALL_MAX_SUBCALLS,
            **chain_kw: Any) -> Tuple[Any, ChainModel, LocalStateStore]:
    chain = ChainModel(v3={POOL_ADDR: model}, **chain_kw)
    store = LocalStateStore(bootstrap_mode=mode, multicall_max_subcalls=max_sub)
    win = store.init_v3_window(chain, POOL_ADDR, model.spacing if spacing_known else None, 500,
                               block_ref=BLOCK_REF, current_block=BLOCK)
    return win, chain, store


def _run_v4(model: V4Model, mode: str, max_sub: int = DEFAULT_MULTICALL_MAX_SUBCALLS,
            **chain_kw: Any) -> Tuple[Any, ChainModel, LocalStateStore]:
    chain = ChainModel(v4={model.pool_id: model}, **chain_kw)
    store = LocalStateStore(bootstrap_mode=mode, multicall_max_subcalls=max_sub)
    win = store.init_v4_window(chain, model.pool_id, V4_POOL_MANAGER_ADDRESS, model.spacing, 500,
                               block_ref=BLOCK_REF, current_block=BLOCK)
    return win, chain, store


# ---------------------------------------------------------------------------
# codec
# ---------------------------------------------------------------------------
def test_codec_matches_eth_abi_and_roundtrips():
    eth_abi = pytest.importorskip("eth_abi")
    calls = [("0x" + "11" * 20, bytes.fromhex("0902f1ac")), ("0x" + "22" * 20, bytes.fromhex("aabbccdd") + b"\x01" * 33),
             ("0x" + "33" * 20, b"")]
    got = ls.encode_aggregate3(calls)
    want = SEL_AGGREGATE3 + eth_abi.encode(
        ["(address,bool,bytes)[]"], [[(a, True, cd) for a, cd in calls]]).hex()
    assert got == want
    ret = eth_abi.encode(["(bool,bytes)[]"], [[(True, b"\x01" * 32), (False, b"\xde\xad"), (True, b"")]])
    assert ls.decode_aggregate3("0x" + ret.hex()) == [(True, b"\x01" * 32), (False, b"\xde\xad"), (True, b"")]
    slots = [bytes([i]) * 32 for i in range(1, 5)]
    assert ls.encode_extsload_array(slots) == SEL_AGGREGATE3[:0] + SEL_EXTSLOAD_ARRAY + eth_abi.encode(
        ["bytes32[]"], [slots]).hex()
    assert ls.decode_bytes32_array("0x" + eth_abi.encode(["bytes32[]"], [slots]).hex()) == slots
    # my fake chain's aggregate3 encoder/decoder agrees with eth_abi too (so the equivalence tests rest on a real ABI)
    chain = ChainModel(v3={POOL_ADDR: V3Model(10, 0, {})})
    cd = ls.encode_aggregate3([(POOL_ADDR, bytes.fromhex(SEL_TICK_SPACING[2:])),
                               (POOL_ADDR, bytes.fromhex(SEL_LIQUIDITY[2:])), ("0x" + "99" * 20, b"\x01\x02")])
    res = chain.call_raw("eth_call", [{"to": MC3, "data": cd}, "latest"])
    dec = eth_abi.decode(["(bool,bytes)[]"], bytes.fromhex(res["result"][2:]))[0]
    assert [d[0] for d in dec] == [True, True, False] and int.from_bytes(dec[0][1], "big") == 10


@pytest.mark.parametrize("bad", ["0x", "0x00", "0x" + "00" * 31, "0xzz"])
def test_codec_rejects_malformed(bad):
    with pytest.raises(ValueError):
        ls.decode_aggregate3(bad)
    with pytest.raises(ValueError):
        ls.decode_bytes32_array(bad)


def test_selectors_are_computed_not_hardcoded():
    assert SEL_AGGREGATE3 == "0x82ad56cb"  # well-known Multicall3.aggregate3 selector
    assert SEL_EXTSLOAD_ARRAY == "0xdbd035ff"  # well-known extsload(bytes32[]) selector


# ---------------------------------------------------------------------------
# V3 equivalence
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("spacing", SPACINGS)
@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("spacing_known", [False, True])
def test_v3_batch_equals_legacy(spacing, layout, spacing_known):
    tick, ticks = _layout(layout, spacing)
    model = V3Model(spacing, tick, ticks)
    old, old_chain, _ = _run_v3(model, "legacy", spacing_known)
    new, new_chain, new_store = _run_v3(model, "batch", spacing_known)
    assert _win_view(new) == _win_view(old)
    assert old.initialized and new.initialized and new.init_reason == "OK"
    assert new.ticks == {raw: net for raw, (_g, net) in ticks.items()}  # liquidityNet by RAW tick
    # request economy + pin consistency
    expected = 2 if not ticks else 3
    assert len(new_chain.requests) == expected == new.bootstrap_calls
    assert len(old_chain.requests) > 17
    assert {r["ref"] for r in new_chain.requests} == {BLOCK_REF}
    assert {r["ref"] for r in old_chain.requests} == {BLOCK_REF}
    assert {r["to"] for r in new_chain.requests} == {MC3}
    assert new.pinned_block == BLOCK
    assert new_store.multicall_subcalls == sum(r["nsub"] for r in new_chain.requests)
    assert new_store.multicall_subcall_failures == 0 and new_store.multicall_rpc_failures == 0


def test_v3_phantom_tick_same_result():
    s = 60
    tick, ticks = _layout("cross_word_positive", s)
    model = V3Model(s, tick, ticks, phantom=(300 * s,))
    old, _, old_store = _run_v3(model, "legacy")
    new, _, new_store = _run_v3(model, "batch")
    assert _win_view(new) == _win_view(old)
    assert not new.initialized and new.init_reason == "TICK_BITMAP_TICKS_INCONSISTENT:1_phantom_tick(s)"
    assert new_store.phantom_ticks_excluded == old_store.phantom_ticks_excluded == 1


@pytest.mark.parametrize("spacing", (10, 200))
@pytest.mark.parametrize("what", ["liq", "one_bitmap_word", "one_tick", "bitmap_words_all_but_one"])
def test_v3_partial_subcall_failure_batch_fails_closed_legacy_unchanged(spacing, what):
    """R20-LBATCH review MAJOR-2: batch is STRICTER than legacy. Legacy (unchanged) still skips a failed
    bitmap word / tick and writes liquidity=0; batch fails the whole window with a fixed reason."""
    tick, ticks = _layout("cross_word_positive", spacing)
    model = V3Model(spacing, tick, ticks)
    first_tick = sorted(ticks)[0]
    if what == "liq":
        pred = lambda kind, arg: kind == "liq"  # noqa: E731
        reason = "SLOT0_CALL_FAILED: LIQUIDITY_SUBCALL_FAILED"
    elif what == "one_bitmap_word":
        pred = lambda kind, arg: kind == "bitmap" and arg == 1  # noqa: E731
        reason = "TICK_BITMAP_CALL_FAILED: MULTICALL_SUBCALL_FAILED"
    elif what == "one_tick":
        pred = lambda kind, arg: kind == "tick" and arg == first_tick  # noqa: E731
        reason = "TICKS_CALL_FAILED: MULTICALL_SUBCALL_FAILED"
    else:
        pred = lambda kind, arg: kind == "bitmap" and arg != 0  # noqa: E731
        reason = "TICK_BITMAP_CALL_FAILED: MULTICALL_SUBCALL_FAILED"
    old, _, _ = _run_v3(model, "legacy", sub_fail=pred)
    assert old.initialized  # legacy behaviour untouched
    if what == "liq":
        assert old.liquidity == 0
    new, _, new_store = _run_v3(model, "batch", sub_fail=pred)
    assert not new.initialized and new.init_reason == reason
    assert new_store.multicall_subcall_failures >= 1


def _v3_short_chain(kind_sel: str, nbytes: int, model: V3Model) -> ChainModel:
    """aggregate3 chain that truncates the returnData of every sub-call whose selector is kind_sel."""
    class Short(ChainModel):
        def _v3_field(self, to, cd):
            ok, rd = super()._v3_field(to, cd)
            return ok, (rd[:nbytes] if ok and "0x" + cd[:4].hex() == kind_sel else rd)
    return Short(v3={POOL_ADDR: model})


@pytest.mark.parametrize("sel,nbytes,reason", [
    (SEL_TICK_BITMAP, 31, "TICK_BITMAP_CALL_FAILED: SUBCALL_SHORT_RETURNDATA"),
    (SEL_TICK_BITMAP, 0, "TICK_BITMAP_CALL_FAILED: SUBCALL_SHORT_RETURNDATA"),
    (SEL_TICKS, 33, "TICKS_CALL_FAILED: SUBCALL_SHORT_RETURNDATA"),
    (SEL_TICKS, 0, "TICKS_CALL_FAILED: SUBCALL_SHORT_RETURNDATA"),
    (SEL_LIQUIDITY, 0, "SLOT0_CALL_FAILED: LIQUIDITY_SUBCALL_FAILED"),
    (SEL_LIQUIDITY, 20, "SLOT0_CALL_FAILED: LIQUIDITY_SUBCALL_FAILED"),
])
def test_v3_short_returndata_fails_window_closed(sel, nbytes, reason):
    tick, ticks = _layout("cross_word_positive", 10)
    model = V3Model(10, tick, ticks)
    win = LocalStateStore(bootstrap_mode="batch").init_v3_window(
        _v3_short_chain(sel, nbytes, model), POOL_ADDR, None, 500, BLOCK_REF, BLOCK)
    assert not win.initialized and win.init_reason == reason


# --- review-found mutants: result-count mismatch / mid-payload truncation / V4 word-count mismatch -------
def test_m10_aggregate3_result_count_mismatch_fails_window():
    """M10: aggregate3 returns a different number of Result entries than calls requested."""
    model = V3Model(10, 5, {})
    for delta in (-1, +1):
        class Skew(ChainModel):
            def call_raw(self, method, params):
                res = super().call_raw(method, params)
                if res.get("ok") and params[0]["to"].lower() == MC3:
                    data = bytes.fromhex(res["result"][2:])
                    arr = int.from_bytes(data[0:32], "big")
                    n = int.from_bytes(data[arr:arr + 32], "big")
                    # re-encode with n+delta results (drop the last / duplicate the last)
                    items = ls.decode_aggregate3(res["result"])
                    items = items[:-1] if delta < 0 else items + [items[-1]]
                    enc = [_w(1 if ok else 0) + _w(0x40) + _w(len(rd)) + _pad(rd) for ok, rd in items]
                    offs, cur = [], 32 * len(enc)
                    for e in enc:
                        offs.append(cur)
                        cur += len(e)
                    res["result"] = "0x" + (_w(0x20) + _w(len(enc)) + b"".join(_w(o) for o in offs) + b"".join(enc)).hex()
                    assert len(enc) == n + delta
                return res
        store = LocalStateStore(bootstrap_mode="batch")
        win = store.init_v3_window(Skew(v3={POOL_ADDR: model}), POOL_ADDR, None, 500, BLOCK_REF, BLOCK)
        assert not win.initialized and win.init_reason == "TICKSPACING_CALL_FAILED: BATCH_DECODE_ERROR"
        assert store.batch_decode_errors == 1 and "results for" in store.last_batch_decode_error


def test_m25_truncation_in_the_middle_of_last_returndata_fails_window():
    """M25: payload cut in the middle of the LAST sub-result's returnData."""
    model = V3Model(10, 5, {})

    class Cut(ChainModel):
        def call_raw(self, method, params):
            res = super().call_raw(method, params)
            if res.get("ok") and params[0]["to"].lower() == MC3:
                res["result"] = res["result"][:-40]  # 20 bytes off the end of the last 32-byte returnData
            return res
    store = LocalStateStore(bootstrap_mode="batch")
    win = store.init_v3_window(Cut(v3={POOL_ADDR: model}), POOL_ADDR, None, 500, BLOCK_REF, BLOCK)
    assert not win.initialized and win.init_reason == "TICKSPACING_CALL_FAILED: BATCH_DECODE_ERROR"
    assert "truncated" in store.last_batch_decode_error
    with pytest.raises(ValueError):
        ls.decode_aggregate3(ChainModel(v3={POOL_ADDR: model}).call_raw(
            "eth_call", [{"to": MC3, "data": ls.encode_aggregate3([(POOL_ADDR, bytes.fromhex(SEL_LIQUIDITY[2:]))])},
                         "latest"])["result"][:-40])


@pytest.mark.parametrize("delta", [-1, +1])
def test_m26_v4_extsload_word_count_mismatch_fails_window(delta):
    """M26: extsload(bytes32[]) returns a different number of words than slots requested."""
    model = V4Model(V4_ID, 10, 5, {})

    class Skew(ChainModel):
        def call_raw(self, method, params):
            res = super().call_raw(method, params)
            if res.get("ok") and params[0]["to"].lower() == PM:
                words = ls.decode_bytes32_array(res["result"])
                words = words[:-1] if delta < 0 else words + [words[-1]]
                res["result"] = "0x" + (_w(0x20) + _w(len(words)) + b"".join(words)).hex()
            return res
    store = LocalStateStore(bootstrap_mode="batch")
    win = store.init_v4_window(Skew(v4={V4_ID: model}), V4_ID, V4_POOL_MANAGER_ADDRESS, 10, 500, BLOCK_REF, BLOCK)
    assert not win.initialized and win.init_reason == "V4_SLOT0_EXTSLOAD_FAILED: BATCH_DECODE_ERROR"
    assert "words for" in store.last_batch_decode_error


def test_batch_decode_error_reason_text_is_fixed_not_variable():
    reasons = set()
    for cut in (10, 40, 90, 150):
        class Cut(ChainModel):
            def call_raw(self, method, params, cut=cut):
                res = super().call_raw(method, params)
                if res.get("ok") and params[0]["to"].lower() == MC3:
                    res["result"] = res["result"][:-cut]
                return res
        w = LocalStateStore(bootstrap_mode="batch").init_v3_window(
            Cut(v3={POOL_ADDR: V3Model(10, 5, {})}), POOL_ADDR, None, 500, BLOCK_REF, BLOCK)
        reasons.add(w.init_reason)
    assert reasons == {"TICKSPACING_CALL_FAILED: BATCH_DECODE_ERROR"}


@pytest.mark.parametrize("known", [False, True])
def test_v3_hard_failure_reason_prefixes_match_legacy(known):
    model = V3Model(10, 5, {})
    cases = {"ts": "TICKSPACING_CALL_FAILED", "slot0": "SLOT0_CALL_FAILED"}
    for kind, prefix in cases.items():
        if known and kind == "ts":
            continue
        old, _, _ = _run_v3(model, "legacy", known, sub_fail=lambda k, a, kind=kind: k == kind)
        new, _, new_store = _run_v3(model, "batch", known, sub_fail=lambda k, a, kind=kind: k == kind)
        assert old.init_reason.startswith(prefix) and new.init_reason.startswith(prefix)
        assert not old.initialized and not new.initialized
        assert new.tick_spacing == old.tick_spacing
        assert new.bootstrap_calls == 1 and new_store.multicall_subcall_failures == 1


@pytest.mark.parametrize("err", ["HTTP 429", "RATE_LIMITED_LOCAL", "timed out", "JSONRPC -32000: header not found"])
@pytest.mark.parametrize("known", [False, True])
def test_v3_whole_request_failure_step1_reason_identical_to_legacy(err, known):
    model = V3Model(10, 5, {})
    rf = lambda n, to, sel: err if n == 1 else None  # noqa: E731
    old, _, _ = _run_v3(model, "legacy", known, req_fail=rf)
    new, _, new_store = _run_v3(model, "batch", known, req_fail=rf)
    prefix = "SLOT0_CALL_FAILED" if known else "TICKSPACING_CALL_FAILED"
    assert old.init_reason == new.init_reason == f"{prefix}: {err}"
    assert not new.initialized and new_store.multicall_rpc_failures == 1


@pytest.mark.parametrize("step,reason", [(2, "TICK_BITMAP_CALL_FAILED"), (3, "TICKS_CALL_FAILED")])
def test_v3_whole_request_failure_later_steps_fail_the_window_closed(step, reason):
    tick, ticks = _layout("cross_word_positive", 10)
    model = V3Model(10, tick, ticks)
    new, chain, _ = _run_v3(model, "batch", req_fail=lambda n, to, sel: "RATE_LIMITED_LOCAL" if n == step else None)
    assert not new.initialized and new.init_reason == f"{reason}: RATE_LIMITED_LOCAL"
    assert new.sqrt_price_x96 is not None and new.ticks == {}
    assert len(chain.requests) == step


def test_v3_undecodable_or_short_multicall_result_is_a_call_failure():
    model = V3Model(10, 5, {})

    class Short(ChainModel):
        def call_raw(self, method, params):
            res = super().call_raw(method, params)
            if res.get("ok") and params[0]["to"].lower() == MC3:
                res["result"] = res["result"][:-130]  # truncate the payload
            return res
    chain = Short(v3={POOL_ADDR: model})
    win = LocalStateStore(bootstrap_mode="batch").init_v3_window(chain, POOL_ADDR, None, 500, BLOCK_REF, BLOCK)
    assert not win.initialized and win.init_reason.startswith("TICKSPACING_CALL_FAILED: BATCH_DECODE_ERROR")


def test_v3_chunking_respects_max_subcalls_and_matches_legacy():
    s = 1
    ticks = {}
    for i in range(300):  # 300 initialized ticks spread over words -8..8 around tick 0
        raw = -2000 + i * 13
        ticks[raw] = (1000 + i, (i - 150) * 10**12)
    model = V3Model(s, 0, ticks)
    old, _, _ = _run_v3(model, "legacy")
    for cap, expect_reqs in ((256, 1 + 1 + 2), (100, 1 + 1 + 3), (64, 1 + 1 + 5), (1000, 3)):
        new, chain, store = _run_v3(model, "batch", max_sub=cap)
        assert _win_view(new) == _win_view(old), cap
        assert len(chain.requests) == expect_reqs, cap
        assert max(r["nsub"] for r in chain.requests) <= min(cap, 1000)
        assert sum(r["nsub"] for r in chain.requests) == 3 + 17 + 300
        assert {r["ref"] for r in chain.requests} == {BLOCK_REF}


# ---------------------------------------------------------------------------
# V4 equivalence
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("spacing", SPACINGS)
@pytest.mark.parametrize("layout", LAYOUTS)
def test_v4_batch_equals_legacy(spacing, layout):
    tick, ticks = _layout(layout, spacing)
    model = V4Model(V4_ID, spacing, tick, ticks)
    old, old_chain, _ = _run_v4(model, "legacy")
    new, new_chain, new_store = _run_v4(model, "batch")
    assert _win_view(new) == _win_view(old)
    assert old.initialized and new.initialized
    assert new.ticks == {raw: net for raw, (_g, net) in ticks.items()}
    assert new.v4_lp_fee == 3000 and new.v4_protocol_fee is not None
    assert len(new_chain.requests) == (2 if not ticks else 3) == new.bootstrap_calls
    assert {r["ref"] for r in new_chain.requests} == {BLOCK_REF} == {r["ref"] for r in old_chain.requests}
    assert {r["to"] for r in new_chain.requests} == {PM} and {r["sel"] for r in new_chain.requests} == {SEL_EXTSLOAD_ARRAY}
    assert new_store.multicall_subcalls == sum(r["nsub"] for r in new_chain.requests) == 2 + 17 + len(ticks)
    assert V4_ID in [k for k in new_store.windows] and new_store.windows[V4_ID] is new  # canonical 0x key


def test_v4_phantom_tick_same_result():
    model = V4Model(V4_ID, 60, 0, {60 * 3: (5, 10**9)}, phantom=(60 * 9,))
    old, _, _ = _run_v4(model, "legacy")
    new, _, _ = _run_v4(model, "batch")
    assert _win_view(new) == _win_view(old)
    assert not new.initialized and new.init_reason.startswith("TICK_BITMAP_TICKS_INCONSISTENT")


@pytest.mark.parametrize("err", ["HTTP 429", "RATE_LIMITED_LOCAL", "timed out"])
def test_v4_whole_request_failure_reasons(err):
    model = V4Model(V4_ID, 10, 5, {10 * 4: (5, 10**9)})
    old, _, _ = _run_v4(model, "legacy", req_fail=lambda n, to, sel: err if n == 1 else None)
    new, _, _ = _run_v4(model, "batch", req_fail=lambda n, to, sel: err if n == 1 else None)
    assert old.init_reason == new.init_reason == f"V4_SLOT0_EXTSLOAD_FAILED: {err}"
    assert not new.initialized
    for step, reason in ((2, "V4_TICK_BITMAP_EXTSLOAD_FAILED"), (3, "V4_TICKS_EXTSLOAD_FAILED")):
        w, chain, _ = _run_v4(model, "batch", req_fail=lambda n, to, sel, step=step: err if n == step else None)
        assert not w.initialized and w.init_reason == f"{reason}: {err}" and len(chain.requests) == step


def test_v4_partial_data_zero_words_and_short_array_handled():
    # all-zero bitmap words (empty window) and a truncated extsload array -> window failure, no exception
    model = V4Model(V4_ID, 10, 5, {})
    new, _, _ = _run_v4(model, "batch")
    assert new.initialized and new.ticks == {}

    class Short(ChainModel):
        def call_raw(self, method, params):
            res = super().call_raw(method, params)
            if res.get("ok") and params[0]["to"].lower() == PM:
                res["result"] = res["result"][:-64]
            return res
    chain = Short(v4={V4_ID: model})
    win = LocalStateStore(bootstrap_mode="batch").init_v4_window(chain, V4_ID, V4_POOL_MANAGER_ADDRESS, 10, 500,
                                                                  BLOCK_REF, BLOCK)
    assert not win.initialized and win.init_reason.startswith("V4_SLOT0_EXTSLOAD_FAILED: BATCH_DECODE_ERROR")


def test_v4_chunking_respects_max_subcalls_and_matches_legacy():
    ticks = {-2000 + i * 7: (50 + i, (i - 100) * 10**11) for i in range(250)}
    model = V4Model(V4_ID, 1, 0, ticks)
    old, _, _ = _run_v4(model, "legacy")
    for cap, expect in ((256, 3), (100, 1 + 1 + 3), (64, 1 + 1 + 4)):
        new, chain, _ = _run_v4(model, "batch", max_sub=cap)
        assert _win_view(new) == _win_view(old), cap
        assert len(chain.requests) == expect, cap
        assert max(r["nsub"] for r in chain.requests) <= cap
        assert {r["ref"] for r in chain.requests} == {BLOCK_REF}


def test_legacy_mode_untouched_and_invalid_mode_rejected():
    tick, ticks = _layout("cross_word_positive", 10)
    _, chain, store = _run_v3(V3Model(10, tick, ticks), "legacy")
    assert len(chain.requests) == 3 + 17 + len(ticks) and store.multicall_subcalls == 0
    assert LocalStateStore().bootstrap_mode == "legacy"  # library default unchanged
    with pytest.raises(ValueError):
        LocalStateStore(bootstrap_mode="nope")


# ---------------------------------------------------------------------------
# CLI / config
# ---------------------------------------------------------------------------
_CLI = ["--registry-file", "a", "--liquidity-state-file", "b", "--out", "c", "--max-runtime-seconds", "1",
        "--cu-budget", "1"]


def test_cli_defaults_and_flags():
    p = build_parser()
    a = p.parse_args(_CLI)
    assert a.local_bootstrap_mode == "batch"
    assert a.local_bootstrap_max_pin_age_blocks == 200 and a.local_bootstrap_cooldown_seconds == 60.0
    assert a.local_bootstrap_multicall_max_subcalls == 256
    b = p.parse_args(_CLI + ["--local-bootstrap-mode", "legacy"])
    assert b.local_bootstrap_mode == "legacy"
    with pytest.raises(SystemExit):
        p.parse_args(_CLI + ["--local-bootstrap-mode", "x"])
    cfg = PipelineConfig()
    assert cfg.local_bootstrap_max_pin_age_blocks == 200 and cfg.local_bootstrap_cooldown_seconds == 60.0
    assert cfg.local_bootstrap_mode == "legacy"  # dataclass default keeps pre-existing callers unchanged


def test_off_mode_has_no_bootstrap_machinery_regardless_of_mode(tmp_path):
    p = _make_pipeline(tmp_path, prescreen="off", local_bootstrap_mode="batch")
    assert p.local_state_store is None and p._bootstrap_queue is None and p._bootstrap_workers == []
    _close(p)


# ---------------------------------------------------------------------------
# pipeline wiring: <= 3 requests/pool, pinned block, summary stats, hot-pool ordering, cooldown jitter
# ---------------------------------------------------------------------------
def _batch_pipeline(tmp_path, chain, **cfg) -> SignalPipeline:
    wl = {POOL_V3: _v3_meta(POOL_V3), POOL_V3B: _v3_meta(POOL_V3B), POOL_V3C: _v3_meta(POOL_V3C), V4_ID: _v4_meta(V4_ID)}
    cfg.setdefault("local_bootstrap_mode", "batch")
    cfg.setdefault("local_bootstrap_workers", 1)
    p = _make_pipeline(tmp_path, watchlist=wl, client=chain, **cfg)
    p.feed_head = 200
    return p


def _v3_chain(**kw) -> ChainModel:
    tick, ticks = _layout("cross_word_positive", 10)
    return ChainModel(v3={POOL_V3: V3Model(10, tick, ticks), POOL_V3B: V3Model(10, tick, ticks),
                          POOL_V3C: V3Model(60, 0, {})}, **kw)


def test_pipeline_batch_bootstrap_three_requests_one_pinned_block_and_summary(tmp_path):
    chain = _v3_chain()
    p = _batch_pipeline(tmp_path, chain)
    assert p._request_window_async(_v3_meta(POOL_V3), 150) == "queued"
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok == 1)
    assert len(chain.requests) == 3 and {r["ref"] for r in chain.requests} == {hex(200)}
    ps = p.prescreen_stats
    assert ps.bootstrap_requests == 3 and p.stats.cu_used == 26 * 3
    assert p.ru_meter.cumulative_counts["eth_call"] == 3
    win = p.local_state_store.windows[POOL_V3]
    assert win.initialized and win.pinned_block == 200 and win.bootstrap_calls == 3
    summ = p._local_prescreen_summary()
    assert summ["bootstrap_mode"] == "batch" and summ["config"]["bootstrap_mode"] == "batch"
    assert summ["bootstrap_job_requests_p50"] == summ["bootstrap_job_requests_p99"] == 3
    # R20-LQ2: +1 = the fee() sub-call the audit/on bootstrap worker adds to V3 step 1 (the fake chain has no fee()
    # model, so it fails; that failure is accounted separately and stays out of multicall_subcall_failures).
    assert summ["multicall_subcalls_total"] == 3 + 17 + 7 + 1 and summ["multicall_subcall_failures_total"] == 0
    # an empty-window pool needs just 2 requests -> p50 2/3, p99 3
    assert p._request_window_async(_v3_meta(POOL_V3C), 150) == "queued"
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok == 2)
    summ = p._local_prescreen_summary()
    assert summ["bootstrap_job_requests_p99"] == 3 and summ["bootstrap_job_requests_p50"] == 2
    assert summ["bootstrap_jobs_measured"] == 2
    _close(p)


def test_pipeline_batch_v4_and_failed_subcalls_counted(tmp_path):
    tick, ticks = _layout("negative", 10)
    chain = ChainModel(v4={V4_ID: V4Model(V4_ID, 10, tick, ticks)},
                       v3={POOL_V3: V3Model(10, 0, {})}, sub_fail=lambda k, a: k == "liq")
    p = _batch_pipeline(tmp_path, chain)
    assert p._request_window_async(_v4_meta(V4_ID), 150) == "queued"
    assert p._request_window_async(_v3_meta(POOL_V3), 150) == "queued"
    st = _v3_state(POOL_V3, 150, tick=77, liquidity=5)
    p.store.states[POOL_V3] = st
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok + p.prescreen_stats.bootstrap_jobs_failed == 2)
    assert p.prescreen_stats.bootstrap_jobs_ok == 1 and p.prescreen_stats.bootstrap_jobs_failed == 1
    w4 = p.local_state_store.windows[V4_ID]
    assert w4.initialized and len(w4.ticks) == len(ticks) and w4.pinned_block == 200
    w3 = p.local_state_store.windows[POOL_V3]
    assert not w3.initialized and w3.init_reason == "SLOT0_CALL_FAILED: LIQUIDITY_SUBCALL_FAILED"
    assert st.liquidity == 5 and st.tick == 77  # a failed liquidity sub-call NEVER writes 0 into PoolState
    assert p._bootstrap_fail_until[POOL_V3] > time.monotonic()
    summ = p._local_prescreen_summary()
    assert summ["multicall_subcall_failures_total"] == 1
    assert summ["multicall_subcalls_total"] == (2 + 17 + len(ticks)) + 3 + 1  # R20-LQ2: +1 fee() sub-call (V3 step 1)
    assert {r["ref"] for r in chain.requests} == {hex(200)}
    _close(p)


def test_pipeline_batch_survives_chain_moving_on_during_job_with_new_default_pin_age(tmp_path):
    """The old 80-block limit killed ~13 s bootstraps; defaults are now 200 blocks AND <= 3 requests."""
    holder: Dict[str, Any] = {}

    def advance(rec):
        holder["p"].feed_head += 40  # 40 blocks (~4 s) between every request

    chain = _v3_chain(on_request=advance)
    p = _batch_pipeline(tmp_path, chain, local_bootstrap_max_pin_age_blocks=PipelineConfig().local_bootstrap_max_pin_age_blocks)
    holder["p"] = p
    assert p._request_window_async(_v3_meta(POOL_V3), 150) == "queued"
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok + p.prescreen_stats.bootstrap_jobs_failed == 1)
    assert p.prescreen_stats.bootstrap_jobs_ok == 1 and p.prescreen_stats.bootstrap_jobs_pin_expired == 0
    _close(p)


def test_pipeline_pin_expired_still_works_in_batch_mode(tmp_path):
    holder: Dict[str, Any] = {}
    chain = _v3_chain(on_request=lambda rec: holder["p"].__setattr__("feed_head", 200 + 81))
    p = _batch_pipeline(tmp_path, chain, local_bootstrap_max_pin_age_blocks=80)
    holder["p"] = p
    p._request_window_async(_v3_meta(POOL_V3), 150)
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_pin_expired == 1)
    assert len(chain.requests) == 1 and p.prescreen_stats.bootstrap_requests == 1  # the 2nd request never issued
    _close(p)


def test_hot_pool_queue_orders_by_score_then_fifo_and_sentinel_last():
    scores = {"a": 1, "b": 5, "c": 5, "d": 0}
    q = _HotPoolQueue(lambda k: scores.get(k, 0))
    q.put(None)
    for k in ("a", "b", "c", "d"):
        q.put((k, {}, 1))
    assert q.qsize() == 4
    got = [q.get()[0] for _ in range(4)]
    assert got == ["b", "c", "a", "d"]
    assert q.get() is None
    # score is evaluated at DEQUEUE time: a pool that became hot while queued jumps ahead
    q.put(("x", {}, 1))
    q.put(("y", {}, 1))
    scores["y"] = 9
    assert q.get()[0] == "y" and q.get()[0] == "x"


def test_pipeline_bootstrap_queue_serves_hottest_pool_first_and_stays_bounded(tmp_path):
    gate = threading.Event()
    entered = threading.Event()
    chain = _v3_chain()

    # gate the very first request so job 0 occupies the single worker while the others queue up
    first = {"done": False}

    def hook(rec):
        if not first["done"]:
            first["done"] = True
            entered.set()
            gate.wait(10)

    chain.on_request = hook
    pools = {f"0x{i:040x}": i for i in range(1, 7)}
    tick, ticks = _layout("cross_word_positive", 10)
    chain.v3.update({k: V3Model(10, tick, ticks) for k in pools})
    wl = {k: _v3_meta(k) for k in pools}
    p = _make_pipeline(tmp_path, watchlist=wl, client=chain, local_bootstrap_mode="batch",
                       local_bootstrap_workers=1, local_bootstrap_queue_max=3)
    p.feed_head = 200
    keys = list(pools)
    assert p._request_window_async(wl[keys[0]], 150) == "queued"  # taken by the worker, blocked at the gate
    assert entered.wait(5)
    assert p._request_window_async(wl[keys[1]], 150) == "queued"
    assert p._request_window_async(wl[keys[2]], 150) == "queued"
    assert p._request_window_async(wl[keys[3]], 150) == "queued"
    assert p._request_window_async(wl[keys[4]], 150) == "queue_full"  # bound (3) still enforced
    # more signals touch the queued pools while they wait (each call counts as one signal hit)
    for _ in range(5):
        assert p._request_window_async(wl[keys[3]], 150) == "in_flight"
    for _ in range(2):
        assert p._request_window_async(wl[keys[2]], 150) == "in_flight"
    assert p._pool_hot_score(keys[3]) == 6 and p._pool_hot_score(keys[2]) == 3 and p._pool_hot_score(keys[1]) == 1
    gate.set()
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok == 4)
    assert len(chain.requests) == 4 * 3  # 4 jobs x 3 batched requests
    installed = [k for k in p.local_state_store.windows]
    assert set(installed) == set(keys[:4])
    # job order = order in which windows were installed by the pump (single worker => results in job order)
    assert installed[0] == keys[0]
    assert installed[1:] == [keys[3], keys[2], keys[1]]  # hottest first (6, 3, 1 hits)
    _close(p)


def test_hot_score_window_is_60_seconds(tmp_path):
    p = _batch_pipeline(tmp_path, _v3_chain())
    now = [1000.0]
    p._audit_clock = lambda: now[0]
    for _ in range(3):
        p._record_pool_signal_hit(POOL_V3)
    assert p._pool_hot_score(POOL_V3) == 3
    now[0] += 59.0
    p._record_pool_signal_hit(POOL_V3)
    assert p._pool_hot_score(POOL_V3) == 4
    now[0] += 2.0  # the first 3 hits are now 61 s old
    assert p._pool_hot_score(POOL_V3) == 1
    assert p._pool_hot_score(POOL_V3B) == 0
    _close(p)


def test_failure_cooldown_has_0_to_20_percent_jitter(tmp_path):
    chain = _v3_chain(req_fail=lambda n, to, sel: "HTTP 429")
    p = _batch_pipeline(tmp_path, chain, local_bootstrap_workers=2)
    p._jitter_rng = random.Random(7)
    keys = [POOL_V3, POOL_V3B, POOL_V3C]
    t0 = time.monotonic()
    for k in keys:
        p._request_window_async(_v3_meta(k), 150)
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_failed == 3)
    t1 = time.monotonic()
    deltas = [p._bootstrap_fail_until[k] for k in keys]
    assert all(t0 + 60.0 <= d <= t1 + 72.0 + 1e-6 for d in deltas)
    assert len({round(d - t0, 3) for d in deltas}) > 1  # not all identical
    assert all(p.local_state_store.windows[k].init_reason == "TICKSPACING_CALL_FAILED: HTTP 429" for k in keys)
    _close(p)


def test_legacy_mode_still_selectable_in_pipeline(tmp_path):
    chain = _v3_chain()
    p = _batch_pipeline(tmp_path, chain, local_bootstrap_mode="legacy")
    p._request_window_async(_v3_meta(POOL_V3), 150)
    assert _pump_until(p, lambda: p.prescreen_stats.bootstrap_jobs_ok == 1)
    assert len(chain.requests) == 3 + 17 + 7 and {r["to"] for r in chain.requests} == {POOL_V3}
    summ = p._local_prescreen_summary()
    assert summ["bootstrap_mode"] == "legacy" and summ["multicall_subcalls_total"] == 0
    assert summ["bootstrap_job_requests_p50"] == 27
    _close(p)


def test_est_cu_is_three_requests_in_batch_mode_and_legacy_estimate_unchanged(tmp_path):
    """R20-LBATCH review MINOR-1: cu_budget pre-check uses 3 x 26 in batch, 2*hw+4 = 20 requests in legacy."""
    for mode, n in (("batch", 3), ("legacy", 20)):
        chain = _v3_chain()
        p = _batch_pipeline(tmp_path, chain, local_bootstrap_mode=mode, cu_budget=26 * n)
        # budget exactly fits one estimated bootstrap -> first is queued, a second (pending est counted) is not
        assert p._request_window_async(_v3_meta(POOL_V3), 150) == "queued"
        assert p._bootstrap_inflight_est_cu[POOL_V3] == 26 * n
        _close(p)
