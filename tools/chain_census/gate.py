#!/usr/bin/env python3
"""
tools/chain_census/gate.py: end-of-run state gate (fail-closed).

Compares the engine's final_state.json.gz (state at block L, the last fully processed block)
with on-chain state read at EXACTLY block L via Multicall3.aggregate3 (allowFailure=true):
  V2: getReserves(); V3-like: slot0()+liquidity() (fallback Algebra globalState());
  V4: PoolManager.extsload of Pool.State slot0 (+0) and liquidity (+3).
Equality is required for reserves / sqrtPriceX96 / tick / liquidity.  Tick tables are NOT compared
(the engine window is refreshed periodically over RPC) -- this is a documented scope limit.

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
    V4_POOLS_BASE_SLOT,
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
DEFAULT_PM = None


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
            pm = p.get("factory")
            if not pm:
                results[pk] = {"status": "ERROR", "error": "NO_POOL_MANAGER_ADDRESS"}
                continue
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
    chain = read_chain_state({k: v for k, v in pools.items() if k not in partial}, reader, block_hex)

    venues: Dict[str, Dict[str, Any]] = {}
    fail_reasons: Counter = Counter()
    samples: List[Dict[str, Any]] = []
    snap_by_verdict: Dict[str, Counter] = {"true": Counter(), "false": Counter()}
    acc: Dict[Tuple[str, str], List[int]] = defaultdict(lambda: [0, 0])  # (venue,factory)->[verified,total]
    for pk, p in pools.items():
        venue = p.get("venue") if p.get("venue") in ("v2", "v3", "v4") else "unknown"
        if pk in partial:
            verdict, diff = "PARTIAL_BLOCK_TOUCHED", {"reason": "engine state inconsistent with chain at L by construction"}
        elif venue != "unknown":
            verdict, diff = compare_pool(venue, p, chain.get(pk, {"status": "ERROR", "error": "NOT_READ"}))
        else:
            verdict, diff = "ERROR", {"error": "UNKNOWN_VENUE"}
        fac = (p.get("factory") or "none").lower()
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
        facs = {f: _group_status(v, t) for (vn, f), (v, t) in acc.items() if vn == venue}
        if not facs and venue == "unknown":
            continue
        v = sum(x["verified"] for x in facs.values())
        t = sum(x["total"] for x in facs.values())
        g = _group_status(v, t)
        if venue == "unknown" and t:
            g["status"] = "STATE_UNVERIFIED"
        if t == 0:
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
        "pools_total": len(pools), "partial_block_touched_count": len(partial & set(pools)), "venues": venues,
        "fail_reasons": dict(fail_reasons), "failure_samples": samples,
        "reserve_from_snapshot_by_verdict": {k: dict(v) for k, v in snap_by_verdict.items() if v},
        "read_blocks": sorted(set(reader.blocks)), "rpc_calls": reader.calls,
        "duration_s": round(time.monotonic() - t0, 3),
        "scope_note": "Compared: reserves / sqrtPriceX96 / tick / liquidity at block L. Tick tables NOT compared "
                      "(engine window is refreshed periodically over RPC).",
    }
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
