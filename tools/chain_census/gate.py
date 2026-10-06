#!/usr/bin/env python3
"""
tools/chain_census/gate.py: end-of-run state gate (fail-closed).

Compares the engine's final_state.json.gz (state at block L, the last fully processed block)
with on-chain state read at EXACTLY block L via Multicall3.aggregate3 (allowFailure=true):
  V2: getReserves(); V3-like: slot0()+liquidity() (fallback Algebra globalState());
  V4: PoolManager.extsload of Pool.State slot0 (+0) and liquidity (+3).
Equality is required for reserves / sqrtPriceX96 / tick / liquidity.  For V3/V4 pools the engine's sampled
ticks (liquidityNet) and bitmap words must also equal the chain at L (reasons TICK_NET_MISMATCH /
BITMAP_MISMATCH / NO_TICK_SAMPLE); the full tick table is NOT compared (sample only).

Fail-closed rules: denominator = ALL pools in final_state; read failures (ERROR / UNSUPPORTED_ABI)
count as unverified; no final_state file -> GATE_NOT_RUN and every venue STATE_UNVERIFIED;
L < head - 100 -> refuse to run (exit 2); venue/factory rate < 0.99 -> STATE_UNVERIFIED.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Slot arithmetic / multicall codecs are imported from the production module (not re-implemented).
from tools.shadow.local_state import (  # noqa: E402
    MULTICALL3_ADDRESS,
    SEL_EXTSLOAD,
    SEL_LIQUIDITY,
    SEL_SLOT0,
    SEL_TICK_BITMAP,
    SEL_TICKS,
    V4_POOLS_BASE_SLOT,
    V4_TICK_BITMAP_OFFSET,
    V4_TICKS_OFFSET,
    _int24_word,
    _keccak256,
    compute_selector,
    decode_aggregate3,
    encode_aggregate3,
)

SEL_GET_RESERVES = compute_selector("getReserves()")
SEL_GLOBAL_STATE = compute_selector("globalState()")
# Pool.State field offsets (tools/shadow/local_state.py init_v4_window: slot0 = state_slot,
# liquidity = state_slot + 3; no named constant exists there for +3).
V4_SLOT0_OFFSET = 0
V4_LIQUIDITY_OFFSET = 3

MAX_SUBCALLS = 200
MAX_WORKERS = 4
MAX_LAG_BLOCKS = 100
RATE_THRESHOLD = 0.99
# Uniswap V4 PoolManager on Robinhood Chain: the engine hard-codes the same constant
# (rh_replay/src/replay.rs:23 `pub const V4_POOL_MANAGER_ADDRESS: [u8; 20] = [0x83, 0x66, 0xa3, 0x9c, 0xc6, 0x70, 0xb4, 0x00,
#  0x1a, 0x11, 0x21, 0xb8, 0xf6, 0xa4, 0x43, 0xa6, 0x43, 0xe4, 0x09, 0x51];`, commit d791b7f).  The registry/final_state
# `factory` field of V4 pools is None in real data and is IGNORED.
V4_POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"


class GateRefused(RuntimeError):
    pass


def _to_int(v: Any) -> Optional[int]:
    if v is None:
        return None
    if isinstance(v, int):
        return v
    s = str(v).strip()
    try:
        return int(s, 16) if s.lower().startswith("0x") else int(s, 10)
    except ValueError:
        return None


def _signed(val: int, bits: int) -> int:
    val &= (1 << bits) - 1
    return val - (1 << bits) if val >= (1 << (bits - 1)) else val


def v4_state_slot(pool_id_hex: str) -> bytes:
    pid = bytes.fromhex(pool_id_hex.lower().replace("0x", "").rjust(64, "0"))
    return _keccak256(pid + V4_POOLS_BASE_SLOT.to_bytes(32, "big"))


def v4_slots(pool_id_hex: str) -> Tuple[bytes, bytes]:
    base = int.from_bytes(v4_state_slot(pool_id_hex), "big")
    return ((base + V4_SLOT0_OFFSET).to_bytes(32, "big"), (base + V4_LIQUIDITY_OFFSET).to_bytes(32, "big"))


class RpcReader:
    """Wraps an RPC client; records every eth_call block parameter and the call count."""

    def __init__(self, client: Any):
        self.client = client
        self.blocks: List[str] = []
        self.calls = 0
        import threading
        self._lock = threading.Lock()

    def call(self, method: str, params: List[Any]) -> Any:
        with self._lock:
            self.calls += 1
            if method == "eth_call":
                self.blocks.append(params[1])
        res = self.client.call(method, params)
        if isinstance(res, dict):
            if res.get("error"):
                raise RuntimeError(str(res["error"]))
            return res.get("result")
        return res


def _multicall(reader: RpcReader, calls: List[Tuple[str, bytes]], block_hex: str) -> List[Tuple[bool, bytes]]:
    """One aggregate3 batch at block_hex.  Raises on RPC failure or decode mismatch."""
    data = encode_aggregate3(calls)
    raw = reader.call("eth_call", [{"to": MULTICALL3_ADDRESS, "data": data}, block_hex])
    out = decode_aggregate3(raw)
    if len(out) != len(calls):
        raise ValueError(f"multicall returned {len(out)} results for {len(calls)} calls")
    return out


def _run_batches(reader: RpcReader, calls: List[Tuple[str, bytes]], block_hex: str):
    """Returns list aligned with calls of (success, bytes, error_str|None)."""
    chunks = [calls[i:i + MAX_SUBCALLS] for i in range(0, len(calls), MAX_SUBCALLS)]

    def one(chunk):
        try:
            return [(s, d, None) for s, d in _multicall(reader, chunk, block_hex)]
        except Exception as e:  # whole batch failed: every sub-call is an error, never a zero
            return [(False, b"", f"BATCH_ERROR:{e}") for _ in chunk]

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        parts = list(ex.map(one, chunks))
    return [r for p in parts for r in p]


def _words(b: bytes) -> List[int]:
    return [int.from_bytes(b[i:i + 32], "big") for i in range(0, len(b) - len(b) % 32, 32)]


def read_chain_state(pools: Dict[str, Dict[str, Any]], reader: RpcReader, block_hex: str) -> Dict[str, Dict[str, Any]]:
    """Returns pool_key -> {"status": "OK"|"ERROR"|"UNSUPPORTED_ABI", "error"?, + decoded fields}."""
    results: Dict[str, Dict[str, Any]] = {}
    calls: List[Tuple[str, bytes]] = []
    index: List[Tuple[str, str]] = []  # (pool_key, tag)

    def add(pk, tag, target, data_hex):
        calls.append((target, bytes.fromhex(data_hex[2:])))
        index.append((pk, tag))

    for pk, p in pools.items():
        venue = p.get("venue")
        if venue == "v2":
            add(pk, "reserves", pk, SEL_GET_RESERVES)
        elif venue == "v3":
            add(pk, "slot0", pk, SEL_SLOT0)
            add(pk, "liq", pk, SEL_LIQUIDITY)
        elif venue == "v4":
            pm = V4_POOL_MANAGER
            s0, lq = v4_slots(pk)
            add(pk, "v4slot0", pm, SEL_EXTSLOAD + s0.hex())
            add(pk, "v4liq", pm, SEL_EXTSLOAD + lq.hex())
        else:
            results[pk] = {"status": "ERROR", "error": f"UNKNOWN_VENUE:{venue}"}

    raw = _run_batches(reader, calls, block_hex)
    per: Dict[str, Dict[str, Tuple[bool, bytes, Optional[str]]]] = defaultdict(dict)
    for (pk, tag), r in zip(index, raw):
        per[pk][tag] = r

    retry: List[str] = []
    for pk, tags in per.items():
        venue = pools[pk]["venue"]
        errs = [t for t, (ok, d, e) in tags.items() if (not ok) or not d]
        if venue == "v3" and "slot0" in errs and "liq" not in errs:
            retry.append(pk)
            continue
        if errs:
            e = next((tags[t][2] for t in errs if tags[t][2]), None)
            results[pk] = {"status": "ERROR", "error": e or f"CALL_FAILED:{','.join(errs)}"}
            continue
        try:
            if venue == "v2":
                w = _words(tags["reserves"][1])
                results[pk] = {"status": "OK", "reserve0": w[0], "reserve1": w[1]}
            elif venue == "v3":
                w = _words(tags["slot0"][1])
                results[pk] = {"status": "OK", "sqrt_price_x96": w[0], "tick": _signed(w[1], 24),
                               "liquidity": _words(tags["liq"][1])[0]}
            else:
                v = _words(tags["v4slot0"][1])[0]
                results[pk] = {"status": "OK", "sqrt_price_x96": v & ((1 << 160) - 1),
                               "tick": _signed(v >> 160, 24), "liquidity": _words(tags["v4liq"][1])[0]}
        except Exception as e:
            results[pk] = {"status": "ERROR", "error": f"DECODE:{e}"}

    if retry:
        gcalls = [(pk, bytes.fromhex(SEL_GLOBAL_STATE[2:])) for pk in retry]
        graw = _run_batches(reader, gcalls, block_hex)
        for pk, (ok, d, e) in zip(retry, graw):
            lq = per[pk]["liq"][1]
            if ok and len(d) >= 64:
                w = _words(d)
                results[pk] = {"status": "OK", "sqrt_price_x96": w[0], "tick": _signed(w[1], 24),
                               "liquidity": _words(lq)[0]}
            elif e:
                results[pk] = {"status": "ERROR", "error": e}
            else:
                results[pk] = {"status": "UNSUPPORTED_ABI", "error": "slot0 and globalState both failed"}
    return results


def _u256(v: int) -> bytes:
    return (v & ((1 << 256) - 1)).to_bytes(32, "big")


def _int_key(v: Any) -> Optional[int]:
    try:
        return int(str(v), 10) if not isinstance(v, int) else v
    except ValueError:
        return None


def split_by_window(p: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Any], List[Any], List[Any]]:
    """Splits the engine samples by the engine window [window_tick_lo, window_tick_hi].
    bitmap_sample is DERIVED from the window's initialized ticks, so a word not fully inside the window can be
    incomplete by construction: it is not compared (WORD_NOT_IN_WINDOW).  Returns
    (ticks_in, words_in, words_out, ticks_out).  Window bounds missing while bitmap_derived is true -> all
    words out (fail-closed); bounds missing and not derived -> everything is compared."""
    lo, hi, sp = _to_int(p.get("window_tick_lo")), _to_int(p.get("window_tick_hi")), _to_int(p.get("tick_spacing"))
    ticks = list(p.get("tick_sample") or [])
    words = list((p.get("bitmap_sample") or {}).keys())
    if lo is None or hi is None:
        if p.get("bitmap_derived"):
            return ticks, [], words, []
        return ticks, words, [], []
    t_in, t_out = [], []
    for t in ticks:
        tk = _int_key(t.get("tick"))
        (t_in if tk is not None and lo <= tk <= hi else t_out).append(t)
    w_in, w_out = [], []
    for w in words:
        wi = _int_key(w)
        ok = wi is not None and sp is not None and sp > 0 and wi * 256 * sp >= lo and (wi * 256 + 255) * sp <= hi
        (w_in if ok else w_out).append(w)
    return t_in, w_in, w_out, [t.get("tick") for t in t_out]


def read_tick_state(pools: Dict[str, Dict[str, Any]], reader: RpcReader, block_hex: str) -> Dict[str, Dict[str, Any]]:
    """For each pool (v3/v4 with tick_sample+bitmap_sample) reads the sampled ticks' liquidityNet and bitmap words
    at block_hex.  Returns pool -> {"ticks": {tick: net|None}, "words": {w: int|None}, "errors": [...]}.
    V3 ABI: ticks(int24) returns liquidityGross(uint128) then liquidityNet(int128), each its own 32-byte word
    (local_state.py _scan_v3_bitmap: data[32:64] signed 128).  V4: PoolManager.extsload of
    keccak(int24_word(raw_tick) + (state_slot+V4_TICKS_OFFSET)); liquidityNet = upper 128 bits of that slot
    (local_state.py _scan_v4_bitmap_batch); bitmap word slot = keccak(word_u256 + (state_slot+V4_TICK_BITMAP_OFFSET))."""
    calls: List[Tuple[str, bytes]] = []
    index: List[Tuple[str, str, int]] = []
    for pk, p in pools.items():
        venue = p["venue"]
        if venue == "v4":
            pm = V4_POOL_MANAGER
            base = int.from_bytes(v4_state_slot(pk), "big")
            ticks_base = (base + V4_TICKS_OFFSET).to_bytes(32, "big")
            bitmap_base = (base + V4_TICK_BITMAP_OFFSET).to_bytes(32, "big")
        t_in, w_in, _w_out, _t_out = split_by_window(p)
        for t in t_in:
            tk = _int_key(t.get("tick"))
            if tk is None:
                continue
            if venue == "v3":
                calls.append((pk, bytes.fromhex(SEL_TICKS[2:]) + _u256(tk)))
            else:
                calls.append((pm, bytes.fromhex(SEL_EXTSLOAD[2:]) + _keccak256(_int24_word(tk) + ticks_base)))
            index.append((pk, "tick", tk))
        for w in w_in:
            wi = _int_key(w)
            if wi is None:
                continue
            if venue == "v3":
                calls.append((pk, bytes.fromhex(SEL_TICK_BITMAP[2:]) + _u256(wi)))
            else:
                calls.append((pm, bytes.fromhex(SEL_EXTSLOAD[2:]) + _keccak256(_u256(wi) + bitmap_base)))
            index.append((pk, "word", wi))
    raw = _run_batches(reader, calls, block_hex)
    out: Dict[str, Dict[str, Any]] = {pk: {"ticks": {}, "words": {}, "errors": []} for pk in pools}
    for (pk, kind, key), (ok, data, err) in zip(index, raw):
        o = out[pk]
        v4 = pools[pk]["venue"] == "v4"
        if not ok or len(data) < (32 if (v4 or kind == "word") else 64):
            o["errors"].append(err or f"CALL_FAILED:{kind}:{key}")
            (o["ticks"] if kind == "tick" else o["words"])[key] = None
        elif kind == "word":
            o["words"][key] = int.from_bytes(data[:32], "big")
        elif v4:
            o["ticks"][key] = _signed(int.from_bytes(data[:32], "big") >> 128, 128)
        else:
            o["ticks"][key] = _signed(int.from_bytes(data[32:64], "big"), 128)
    return out


def word_consistency(eng: Dict[str, Any], wi: int, ev: int, cv: Optional[int]) -> Tuple[str, int]:
    """Compares one bitmap word.  Returns ("equal"|"zero_net_stale"|"mismatch", n_stale_bits).
    Benign case: every bit the ENGINE has but the chain lacks is a tick present in the engine's tick_sample with
    liquidity_net == 0 (burned to zero; the engine keeps a zero-net entry, harmless since crossing adds 0).
    A bit missing in the engine (chain has, engine lacks), or an extra bit whose tick is not in tick_sample
    (net unknown) / has net != 0, stays a mismatch."""
    if cv is None:
        return "mismatch", 0
    if ev == cv:
        return "equal", 0
    if cv & ~ev:                                   # chain has bits the engine lacks
        return "mismatch", 0
    sp = _to_int(eng.get("tick_spacing"))
    if sp is None or sp <= 0:
        return "mismatch", 0
    nets = {}
    for t in eng.get("tick_sample") or []:
        tk, net = _int_key(t.get("tick")), _to_int(t.get("liquidity_net"))
        if tk is not None and net is not None:
            nets[tk] = net
    extra = ev & ~cv
    n = 0
    for bit in range(256):
        if (extra >> bit) & 1:
            tick = (wi * 256 + bit) * sp
            if nets.get(tick) != 0:
                return "mismatch", 0
            n += 1
    return "zero_net_stale", n


def compare_ticks(eng: Dict[str, Any], chain: Dict[str, Any]) -> Tuple[str, Optional[Dict[str, Any]], List[int], int]:
    """Returns (verdict, first_diff, matched_words, zero_net_stale_ticks).  verdict: VERIFIED|NO_TICK_SAMPLE|
    TICK_NET_MISMATCH|BITMAP_MISMATCH|ERROR.  Only samples inside the engine window are compared; matched_words are
    the in-window sampled words equal (or benignly zero-net-stale) on chain."""
    if eng.get("tick_sample") is None or eng.get("bitmap_sample") is None:
        return "NO_TICK_SAMPLE", None, [], 0
    t_in, w_in, _w_out, _t_out = split_by_window(eng)
    matched: List[int] = []
    stale = 0
    first_bad = None
    for w in w_in:
        wi, ev = _int_key(w), _to_int(eng["bitmap_sample"][w])
        if wi is None or ev is None:
            first_bad = first_bad or {"word": wi, "engine": ev, "chain": None}
            continue
        st, n = word_consistency(eng, wi, ev, chain["words"].get(wi))
        if st == "mismatch":
            first_bad = first_bad or {"word": wi, "engine": ev, "chain": chain["words"].get(wi)}
        else:
            matched.append(wi)
            stale += n
    matched.sort()
    if chain["errors"]:
        return "ERROR", {"error": chain["errors"][0]}, matched, stale
    for t in t_in:
        tk, ev = _int_key(t.get("tick")), _to_int(t.get("liquidity_net"))
        if tk is None or ev is None:
            return "TICK_NET_MISMATCH", {"tick": t.get("tick"), "error": "UNPARSABLE_ENGINE_SAMPLE"}, matched, stale
        if chain["ticks"].get(tk) != ev:
            return "TICK_NET_MISMATCH", {"tick": tk, "engine": ev, "chain": chain["ticks"].get(tk)}, matched, stale
    if first_bad is not None:
        return "BITMAP_MISMATCH", first_bad, matched, stale
    return "VERIFIED", None, matched, stale


def engine_state_class(venue: str, p: Dict[str, Any]) -> Optional[str]:
    """NO_ENGINE_STATE: the engine never created state for this pool (watchlist pool never touched):
    last_applied_block present-and-null, or none of the state fields present.  NO_ENGINE_STATE_NO_WINDOW:
    V3/V4 with price state but an explicitly uninitialized tick window.  Both are counted but are NOT in the
    verification denominator (nothing to verify), and are never EPISODE-verified."""
    if "last_applied_block" in p and p["last_applied_block"] is None:
        return "NO_ENGINE_STATE"
    fields = ["reserve0", "reserve1"] if venue == "v2" else ["sqrt_price_x96", "tick", "liquidity"]
    if all(p.get(f) is None for f in fields):
        return "NO_ENGINE_STATE"
    if venue in ("v3", "v4") and p.get("window_initialized") is False:
        return "NO_ENGINE_STATE_NO_WINDOW"
    return None


def compare_pool(venue: str, eng: Dict[str, Any], chain: Dict[str, Any]) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Returns (verdict, first_diff).  verdict in VERIFIED|MISMATCH|ERROR|UNSUPPORTED_ABI|MISSING_ENGINE_FIELD."""
    if chain.get("status") != "OK":
        return chain.get("status", "ERROR"), {"error": chain.get("error")}
    fields = ["reserve0", "reserve1"] if venue == "v2" else ["sqrt_price_x96", "tick", "liquidity"]
    for f in fields:
        ev = _to_int(eng.get(f))
        if ev is None:
            return "MISSING_ENGINE_FIELD", {"field": f}
        if ev != chain[f]:
            return "MISMATCH", {"field": f, "engine": ev, "chain": chain[f]}
    return "VERIFIED", None


def _group_status(verified: int, total: int) -> Dict[str, Any]:
    rate = (verified / total) if total else 0.0
    if total == 0:
        status = "NO_POOLS"
    else:
        status = "VERIFIED" if rate >= RATE_THRESHOLD else "STATE_UNVERIFIED"
    return {"verified": verified, "total": total, "rate": rate, "status": status}


def not_run_result(reason: str) -> Dict[str, Any]:
    return {
        "status": "GATE_NOT_RUN", "reason": reason, "flags": [],
        "venues": {v: {"verified": 0, "total": 0, "rate": 0.0, "status": "STATE_UNVERIFIED", "by_factory": {}}
                   for v in ("v2", "v3", "v4")},
        "read_blocks": [], "rpc_calls": 0, "duration_s": 0.0,
    }


def run_gate(final_state_path: Optional[Path], client: Any, out_path: Optional[Path] = None) -> Dict[str, Any]:
    """Runs the gate and returns the result dict (also written to out_path).  Raises GateRefused
    (after writing a REFUSED result) when L < head - 100 or Multicall3 is not deployed."""
    t0 = time.monotonic()

    def finish(res):
        if out_path:
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(res, f, indent=2, sort_keys=True)
        return res

    if final_state_path is None or not Path(final_state_path).exists():
        return finish(not_run_result("final_state file missing"))
    op = gzip.open if str(final_state_path).endswith(".gz") else open
    with op(final_state_path, "rt", encoding="utf-8") as f:
        fs = json.load(f)
    L = fs.get("last_applied_block")
    pools: Dict[str, Dict[str, Any]] = {k.lower(): v for k, v in (fs.get("pools") or {}).items()}
    if not isinstance(L, int) or isinstance(L, bool):
        return finish(not_run_result("final_state has no integer last_applied_block"))

    reader = RpcReader(client)
    head = _to_int(reader.call("eth_blockNumber", []))
    if head is None or L < head - MAX_LAG_BLOCKS:
        res = not_run_result(f"REFUSED: L={L} < head-{MAX_LAG_BLOCKS} (head={head})")
        res["status"] = "REFUSED"
        res["L"], res["head"] = L, head
        finish(res)
        raise GateRefused(res["reason"])
    block_hex = hex(L)
    code = reader.call("eth_getCode", [MULTICALL3_ADDRESS, block_hex])
    if not code or code in ("0x", "0x0"):
        res = not_run_result("REFUSED: Multicall3 not deployed")
        res["status"] = "REFUSED"
        res["L"], res["head"] = L, head
        finish(res)
        raise GateRefused(res["reason"])

    partial = {x.lower() for x in (fs.get("partial_block_touched_pools") or [])}
    partial |= {k for k, v in pools.items() if v.get("touched_in_partial_block")}
    # Partial-block-touched pools stay in the denominator but are never compared / never verified.
    no_state = {k: engine_state_class(v.get("venue"), v) for k, v in pools.items()
                if v.get("venue") in ("v2", "v3", "v4") and engine_state_class(v.get("venue"), v)}
    chain = read_chain_state({k: v for k, v in pools.items() if k not in partial and k not in no_state}, reader, block_hex)

    # tick-table sample check: only pools whose price/liquidity already verified (budget-aware)
    t_tick = time.monotonic()
    calls_before = reader.calls
    price_ok = {pk for pk, p in pools.items()
                if pk not in partial and pk not in no_state and p.get("venue") in ("v3", "v4")
                and compare_pool(p["venue"], p, chain.get(pk, {"status": "ERROR"}))[0] == "VERIFIED"
                and p.get("tick_sample") is not None and p.get("bitmap_sample") is not None}
    tick_chain = read_tick_state({k: pools[k] for k in price_ok}, reader, block_hex) if price_ok else {}
    tick_counts: Counter = Counter()
    verified_words: Dict[str, List[int]] = {}
    ticks_checked = words_checked = words_not_in_window = ticks_not_in_window = zero_net_stale_ticks = 0
    for pk, tc in tick_chain.items():
        t_in, w_in, w_out, t_out = split_by_window(pools[pk])
        ticks_checked += len(t_in)
        words_checked += len(w_in)
        words_not_in_window += len(w_out)
        ticks_not_in_window += len(t_out)
        v, d, mw, zs = compare_ticks(pools[pk], tc)
        zero_net_stale_ticks += zs
        tick_chain[pk] = {"verdict": v, "diff": d}
        verified_words[pk] = mw
        tick_counts[v] += 1
    tick_check = {"pools_checked": len(tick_chain), "ticks_checked": ticks_checked, "words_checked": words_checked, "zero_net_stale_ticks": zero_net_stale_ticks,
                  "words_not_in_window": words_not_in_window, "ticks_not_in_window": ticks_not_in_window,
                  "extra_rpc_calls": reader.calls - calls_before, "elapsed_s": round(time.monotonic() - t_tick, 3),
                  "verdict_counts": dict(tick_counts)}

    venues: Dict[str, Dict[str, Any]] = {}
    fail_reasons: Counter = Counter()
    samples: List[Dict[str, Any]] = []
    snap_by_verdict: Dict[str, Counter] = {"true": Counter(), "false": Counter()}
    acc: Dict[Tuple[str, str], List[int]] = defaultdict(lambda: [0, 0, 0])  # (venue,factory)->[verified,total,no_state]
    pool_verdicts: Dict[str, Dict[str, Any]] = {}
    no_state_counts: Counter = Counter()
    for pk, p in pools.items():
        venue = p.get("venue") if p.get("venue") in ("v2", "v3", "v4") else "unknown"
        fac0 = ("v4pm" if venue == "v4" else (p.get("factory") or "none")).lower()
        if pk in no_state and pk not in partial:
            acc[(venue, fac0)][2] += 1
            no_state_counts[no_state[pk]] += 1
            pool_verdicts[pk] = {"pool": pk, "venue": venue, "factory": fac0, "verdict": no_state[pk]}
            continue
        if pk in partial:
            verdict, diff = "PARTIAL_BLOCK_TOUCHED", {"reason": "engine state inconsistent with chain at L by construction"}
        elif venue != "unknown":
            verdict, diff = compare_pool(venue, p, chain.get(pk, {"status": "ERROR", "error": "NOT_READ"}))
        else:
            verdict, diff = "ERROR", {"error": "UNKNOWN_VENUE"}
        if verdict == "VERIFIED" and venue in ("v3", "v4") and pk not in partial:
            if pk in tick_chain:
                verdict, diff = tick_chain[pk]["verdict"], tick_chain[pk]["diff"]
            else:
                verdict, diff = "NO_TICK_SAMPLE", None
        fac = fac0
        pool_verdicts[pk] = {"pool": pk, "venue": venue, "factory": fac, "verdict": verdict, "first_diff": diff}
        a = acc[(venue, fac)]
        a[1] += 1
        if verdict == "VERIFIED":
            a[0] += 1
        else:
            fail_reasons[verdict] += 1
            if len(samples) < 20:
                s = {"pool": pk, "venue": venue, "factory": fac, "verdict": verdict, "first_diff": diff}
                for k in ("last_applied_block", "log_index", "update_count", "reserve_source_block",
                          "reserve_from_snapshot", "window_last_event_block"):
                    if k in p:
                        s[k] = p[k]
                samples.append(s)
        if "reserve_from_snapshot" in p:
            snap_by_verdict["true" if p["reserve_from_snapshot"] else "false"][verdict] += 1

    for venue in ("v2", "v3", "v4", "unknown"):
        facs = {}
        for (vn, f), (v, t, ns) in acc.items():
            if vn == venue:
                facs[f] = _group_status(v, t)
                facs[f]["no_engine_state"] = ns
                if t == 0 and ns:
                    facs[f]["status"] = "NO_ENGINE_STATE_ONLY"
        if not facs and venue == "unknown":
            continue
        v = sum(x["verified"] for x in facs.values())
        t = sum(x["total"] for x in facs.values())
        g = _group_status(v, t)
        g["no_engine_state"] = sum(x["no_engine_state"] for x in facs.values())
        if t == 0 and g["no_engine_state"]:
            g["status"] = "NO_ENGINE_STATE_ONLY"
        if venue == "unknown" and t:
            g["status"] = "STATE_UNVERIFIED"
        if t == 0 and not g["no_engine_state"]:
            g["status"] = "STATE_UNVERIFIED" if venue != "unknown" else g["status"]
        g["by_factory"] = facs
        venues[venue] = g

    flags: List[str] = []
    if fs.get("stop_reason") == "error":
        flags.append("ENGINE_STOPPED_ON_ERROR")
    if fs.get("last_block_complete") is False:
        flags.append("LAST_BLOCK_INCOMPLETE")
    res = {
        "status": "ENGINE_STOPPED_ON_ERROR" if "ENGINE_STOPPED_ON_ERROR" in flags else "OK",
        "flags": flags, "L": L, "head": head, "stop_reason": fs.get("stop_reason"),
        "pools_total": len(pools), "no_engine_state_counts": dict(no_state_counts),
        "rate_note": "venue/factory rates are a health indicator only; per-pool verdicts (pool_verdicts_file) drive episode exclusion",
        "partial_block_touched_count": len(partial & set(pools)), "venues": venues,
        "fail_reasons": dict(fail_reasons), "failure_samples": samples,
        "tick_check": tick_check, "verified_bitmap_words": verified_words,
        "reserve_from_snapshot_by_verdict": {k: dict(v) for k, v in snap_by_verdict.items() if v},
        "read_blocks": sorted(set(reader.blocks)), "rpc_calls": reader.calls,
        "duration_s": round(time.monotonic() - t0, 3),
        "scope_note": "Compared at block L: reserves / sqrtPriceX96 / tick / liquidity, plus (V3/V4) sampled ticks' "
                      "liquidityNet and sampled bitmap words. The full tick table is NOT compared (sample only).",
    }
    if out_path:
        vf = Path(out_path).parent / "gate_pools.jsonl.gz"
        with gzip.open(vf, "wt", encoding="utf-8") as g:
            for pk in sorted(pool_verdicts):
                g.write(json.dumps(pool_verdicts[pk]) + "\n")
        res["pool_verdicts_file"] = str(vf)
    return finish(res)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="End-of-run state gate (fail-closed)")
    p.add_argument("--rpc", type=str, default="http://172.31.19.150:8547")
    p.add_argument("--final-state", type=Path, required=True, help="engine final_state.json.gz")
    p.add_argument("--out", type=Path, default=Path("gate_result.json"))
    p.add_argument("--max-rps", type=float, default=30.0)
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    from tools.chain_census.collect import HttpRpcClient, RateLimiter
    client = HttpRpcClient(args.rpc, RateLimiter(args.max_rps))
    try:
        res = run_gate(args.final_state, client, args.out)
    except GateRefused as e:
        print(f"GATE REFUSED: {e}", file=sys.stderr)
        return 2
    print(f"gate status={res['status']} -> {args.out}")
    if res["status"] == "GATE_NOT_RUN":
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
