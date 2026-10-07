#!/usr/bin/env python3
"""
tools/chain_census/tri_scanner.py: read-only live triangular-cycle scanner (census extension step 3).

Follows the engine's decisions.jsonl (applied=true -> the touched pool) plus a periodic sweep of the Top-K pools,
enumerates 3-leg cycles base -> X -> Y -> base (base in {USDG, WETH}) that run through the touched pool and prices
each cycle EXACTLY with ONE eth_call of contracts/TriangularQuoter.sol `quoteTriangular` (injected by state override at
0x...4663, all sizes in one call, pinned to one head block; hooks really execute inside eth_call).

Safety: only eth_call / eth_blockNumber / eth_getBlockByNumber (onchain_quoter.ALLOWED_METHODS, enforced by
MeteredClient), no signing, no sending.  Token bucket (retries included), quiet / pause files, node-lag auto pause and
stop file are the onchain_quoter machinery, reused.  All amounts are THEORETICAL values, never extrapolated.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.chain_census import onchain_quoter as O  # noqa: E402  (bucket, whitelist, pacer, follower, USD math, PoolKey)
from tools.triangular_quote import (  # noqa: E402  (reused ABI codec of the on-chain TriangularQuoter)
    decode_triangular_result, decode_triangular_revert, encode_quote_triangular, get_triangular_quoter_bytecode,
    sanitize_pool_address)
from tools.stock_token_radar_engine import MEDIAN_GAS_USED  # noqa: E402

ZERO_ADDR = O.ZERO_ADDR
BASE_NAMES = {"USDG": O.USDG_ADDR, "WETH": O.WETH_ADDR, "USDC": O.USDC_ADDR}
GAS_UNITS_TRI_DEFAULT = int(MEDIAN_GAS_USED * 1.5)       # ESTIMATE: 2-leg median x 1.5, not measured for 3 legs

ST_QUOTED, ST_ERROR, ST_STALE = "QUOTED", "ERROR", "STALE"
ST_HEAD_BEHIND = "HEAD_BEHIND_SIGNAL"
ST_LEG_FAILED, ST_ZERO_LEG, ST_NO_VALID, ST_EMPTY = "LegQuoteFailed", "ZeroLegOutput", "NoValidQuotes", "REVERT_EMPTY"
ST_DUP, ST_THROTTLED, ST_SUPERSEDED = "DUP", "THROTTLED_CYCLE", "SUPERSEDED"
ST_RATE, ST_PENDING_END = "RATE_LIMITED", "PENDING_AT_SHUTDOWN"
HOOK_REVERT_LABEL = "HOOK_REVERT = hook 拒绝我方调用者（可能为白名单/限制交易者），对我方不可达"


# ----------------------------------------------------------------------------- pool graph
class PoolRec(NamedTuple):
    pool: str
    t0: str
    t1: str
    key: bytes
    info: Dict[str, Any]
    volume: float

    @property
    def venue(self) -> str:
        return self.info["venue"]

    @property
    def hooked(self) -> bool:
        return bool(self.info.get("hooked"))


def classify_venue(meta: Dict[str, Any]) -> Optional[str]:
    """v4 / v3 (any concentrated-liquidity clone incl. Algebra, Pancake, Ramses) / v2, None when unknown."""
    pool = str(meta.get("pool") or "")
    if meta.get("is_v4") or len(pool) == 66 or "v4" in str(meta.get("venue", "")):
        return "v4"
    if meta.get("is_v3") or "v3" in str(meta.get("venue", "")) or meta.get("kind") in ("v3", "algebra"):
        return "v3"
    if meta.get("kind") == "v2" or "v2" in str(meta.get("venue", "")) or meta.get("is_v3") is False:
        return "v2"
    return None


class Graph:
    def __init__(self) -> None:
        self.pools: Dict[str, PoolRec] = {}
        self.pair_pools: Dict[frozenset, List[str]] = {}
        self.nbrs: Dict[str, set] = {}
        self.excluded: Counter = Counter()
        self.max_pools_per_pair = 3

    def best_volume(self, a: str, b: str) -> float:
        lst = self.pair_pools.get(frozenset((a, b))) or []
        return self.pools[lst[0]].volume if lst else 0.0

    def top_pools(self, k: int) -> List[str]:
        return [p for p, _ in sorted(((p, r.volume) for p, r in self.pools.items()), key=lambda x: (-x[1], x[0]))[:k]]

    def stats(self) -> Dict[str, Any]:
        return {"pools": len(self.pools), "pairs": len(self.pair_pools), "tokens": len(self.nbrs),
                "single_pool_pairs": sum(1 for v in self.pair_pools.values() if len(v) == 1),
                "by_venue": dict(Counter(r.venue for r in self.pools.values())),
                "hooked_pools": sum(1 for r in self.pools.values() if r.hooked),
                "excluded": dict(self.excluded), "max_pools_per_pair": self.max_pools_per_pair}


def build_graph(meta: Dict[str, Dict[str, Any]], max_pools_per_pair: int = 3, v2_fee_bps: int = 0,
                v2_fee_table: Optional[Dict[str, Any]] = None) -> Graph:
    """token -> pool adjacency from pool metadata.  Keeps status==RESOLVED pools with a known fee and a known venue
    (v2 / v3-like / v4 incl. hooked); single-pool pairs are KEPT (a triangle needs them).  Per token pair only the
    `max_pools_per_pair` pools with the highest usd_volume.  V2 pools without a trustworthy fee are dropped unless
    v2_fee_bps > 0 (then that fee is assumed and flagged v2_fee_assumed).  V4 PoolKey is keccak-checked against the id."""
    g = Graph()
    g.max_pools_per_pair = max_pools_per_pair
    by_pair: Dict[frozenset, List[PoolRec]] = {}
    for pool, m in meta.items():
        pool = pool.lower()
        inferred = (v2_fee_table or {}).get(pool)
        if isinstance(inferred, dict):
            inferred = inferred.get("fee_bps") if inferred.get("status") != "UNRESOLVED" else None
        if isinstance(inferred, int) and 0 < inferred < 10000:
            m = dict(m, fee=inferred, _v2_fee_source="INFERRED")
        if str(m.get("status") or "").upper() != "RESOLVED":
            g.excluded["NOT_RESOLVED"] += 1
            continue
        t0, t1 = O.norm_token(m.get("token0")), O.norm_token(m.get("token1"))
        if not m.get("token0") or not m.get("token1") or t0 == t1:
            g.excluded["BAD_TOKENS"] += 1
            continue
        venue = classify_venue(dict(m, pool=pool))
        if venue is None:
            g.excluded["UNKNOWN_VENUE"] += 1
            continue
        fee = m.get("fee")
        if venue == "v2":
            if not (isinstance(fee, int) and 0 < fee < 10000) and v2_fee_bps <= 0:
                g.excluded["V2_FEE_UNKNOWN"] += 1
                continue
        elif fee is None:
            g.excluded["FEE_UNKNOWN"] += 1
            continue
        try:
            key, info = O.encode_pool_key(dict(m, pool=pool), v2_fee_bps if v2_fee_bps > 0 else 30)
        except ValueError as ex:
            g.excluded[str(ex).split(":")[0]] += 1
            continue
        if info["venue"] != venue:
            g.excluded["VENUE_MISMATCH"] += 1
            continue
        if venue == "v2" and m.get("_v2_fee_source") == "INFERRED":
            info["v2_fee_source"] = "INFERRED"
            info["v2_fee_assumed"] = False
        if venue == "v4" and O.keccak_hex(key) != pool:
            g.excluded["POOLKEY_MISMATCH"] += 1
            continue
        vol = m.get("usd_volume")
        vol = float(vol) if isinstance(vol, (int, float)) and not isinstance(vol, bool) else 0.0
        by_pair.setdefault(frozenset((t0, t1)), []).append(PoolRec(pool, t0, t1, key, info, vol))
    for pair, recs in by_pair.items():
        recs.sort(key=lambda r: (-r.volume, r.pool))
        kept = recs[:max_pools_per_pair]
        g.excluded["PAIR_CAP"] += len(recs) - len(kept)
        g.pair_pools[pair] = [r.pool for r in kept]
        for r in kept:
            g.pools[r.pool] = r
        a, b = tuple(pair)
        g.nbrs.setdefault(a, set()).add(b)
        g.nbrs.setdefault(b, set()).add(a)
    return g


def load_graph_meta(watchlist: Optional[Path], registry: Optional[Path]) -> Dict[str, Dict[str, Any]]:
    """Registry entry as the base, watchlist fields (non-null) override: the census watchlist carries usd_volume and
    tick_spacing, the registry carries status / venue / fee."""
    out: Dict[str, Dict[str, Any]] = {}
    for path in (registry, watchlist):
        if not path:
            continue
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        pools = d.get("pools") if isinstance(d.get("pools"), dict) else d
        for k, v in pools.items():
            if isinstance(v, dict) and v.get("token0") and v.get("token1"):
                cur = out.setdefault(k.lower(), {})
                cur.update({kk: vv for kk, vv in v.items() if vv is not None})
    return out


# ----------------------------------------------------------------------------- cycle enumeration
class Cycle(NamedTuple):
    tokens: Tuple[str, str, str]       # tokens[0] = base; leg i swaps tokens[i] -> tokens[(i+1)%3] in pools[i]
    pools: Tuple[str, str, str]

    @property
    def key(self) -> Tuple[Tuple[str, str, str], Tuple[str, str, str]]:
        return (self.pools, self.tokens)       # three pools + direction (token order)


def enumerate_cycles(g: Graph, trigger: str, bases: List[str], max_z: int = 5, max_cycles: int = 12) -> List[Cycle]:
    """Cycles through the touched pool P (tokens X/Y):
      base not in P : base->X->Y->base and base->Y->X->base, P is the middle leg
      base in P     : with x the other token, z in the tokens that have pools with both x and base (best `max_z` by
                      liquidity): base->x->z->base (P first) and base->z->x->base (P last)
    Each edge picks a pool from the pair list (best volume first); candidates are ranked by the sum of pool ranks of the
    non-P edges (+ the z rank), ties by base order / direction, and cut at `max_cycles`.  Deduped by (pools, tokens)."""
    P = g.pools.get(trigger.lower())
    if P is None:
        return []
    X, Y = P.t0, P.t1
    cands: List[Tuple[Tuple, Cycle]] = []
    for bi, b in enumerate(bases):
        if b not in (X, Y):
            for d, (a, c) in enumerate(((X, Y), (Y, X))):                  # b -> a -> c -> b
                e0, e2 = g.pair_pools.get(frozenset((b, a))), g.pair_pools.get(frozenset((c, b)))
                if not e0 or not e2:
                    continue
                for i0, p0 in enumerate(e0):
                    for i2, p2 in enumerate(e2):
                        cands.append(((i0 + i2, bi, d, 0, i0, i2), Cycle((b, a, c), (p0, P.pool, p2))))
        else:
            x = Y if X == b else X
            zs = [z for z in (g.nbrs.get(x, set()) & g.nbrs.get(b, set())) if z not in (b, x)]
            zs.sort(key=lambda z: (-(g.best_volume(x, z) + g.best_volume(z, b)), z))
            for zi, z in enumerate(zs[:max_z]):
                exz, ezb = g.pair_pools.get(frozenset((x, z))), g.pair_pools.get(frozenset((z, b)))
                if not exz or not ezb:
                    continue
                for i1, p1 in enumerate(exz):
                    for i2, p2 in enumerate(ezb):
                        cands.append(((zi + i1 + i2, bi, 0, zi, i1, i2), Cycle((b, x, z), (P.pool, p1, p2))))
                        cands.append(((zi + i1 + i2, bi, 1, zi, i1, i2), Cycle((b, z, x), (p2, p1, P.pool))))
    cands.sort(key=lambda c: (c[0], c[1].pools))
    out, seen = [], set()
    for _, cyc in cands:
        if cyc.key in seen or len(set(cyc.pools)) != 3 or len(set(cyc.tokens)) != 3:
            continue
        seen.add(cyc.key)
        out.append(cyc)
        if len(out) >= max_cycles:
            break
    return out


# ----------------------------------------------------------------------------- ABI / revert classification
def encode_cycle_call(g: Graph, cyc: Cycle, amounts: List[int]) -> str:
    """quoteTriangular calldata.  V4 legs pass the ZERO address in the `address pool` slot (a 32-byte pool id there makes
    the Solidity ABI decoder revert before any inner call); the PoolKey bytes carry the identity."""
    pools, keys = [], []
    for p in cyc.pools:
        rec = g.pools[p]
        if rec.venue == "v4":
            arg = ZERO_ADDR
        else:
            if len(p.lower().replace("0x", "")) > 40:
                raise ValueError(f"NOT_AN_ADDRESS:{p}")
            arg = p
        pools.append("0x" + sanitize_pool_address(arg, rec.key)[-40:])
        keys.append(rec.key)
    return encode_quote_triangular(pools, keys, list(cyc.tokens), amounts)


def classify_tri_revert(data: bytes, cyc: Cycle) -> Tuple[str, Dict[str, Any]]:
    """(status, revert) of quoteTriangular revert data: LegQuoteFailed (leg index, pool, inner; inner WrappedError ->
    HOOK_REVERT) / ZeroLegOutput / NoValidQuotes / REVERT_EMPTY / REVERT_<selector>."""
    if not data:
        return ST_EMPTY, {"status": ST_EMPTY}
    dec = decode_triangular_revert(data.hex())
    et = dec.get("error_type")
    if et == "LegQuoteFailed":
        leg = int(dec["leg_index"])
        raw = bytes.fromhex(dec["inner_reason_hex"][2:])
        inner = O.classify_revert(raw)
        return ST_LEG_FAILED, {"status": ST_LEG_FAILED, "leg_index": leg,
                               "pool": cyc.pools[leg] if 0 <= leg < 3 else dec.get("pool"), "inner": inner}
    if et == "ZeroLegOutput":
        leg = int(dec["leg_index"])
        return ST_ZERO_LEG, {"status": ST_ZERO_LEG, "leg_index": leg, "pool": cyc.pools[leg] if 0 <= leg < 3 else dec.get("pool")}
    if et == "NoValidQuotes":
        return ST_NO_VALID, {"status": ST_NO_VALID}
    s = "REVERT_" + data[:4].hex()
    return s, {"status": s}


def hook_revert_of(revert: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The HOOK_REVERT dict inside a LegQuoteFailed revert, else None."""
    if isinstance(revert, dict):
        inner = revert.get("inner")
        if isinstance(inner, dict) and inner.get("status") == "HOOK_REVERT":
            return inner
    return None


# ----------------------------------------------------------------------------- quoting
class TriQuoter:
    def __init__(self, client: O.MeteredClient, graph: Graph, bytecode: str, sizes_usd: List[float], gas_units: int,
                 hook_gas_extra: int, max_lag_blocks: int, next_block_max_wait_blocks: int = 20,
                 head_refresh_s: float = 0.2, clock: Callable[[], float] = time.monotonic,
                 max_head_wait_s: float = 2.0, sleep: Callable[[float], None] = time.sleep):
        self.client, self.graph = client, graph
        self.sizes_usd = sorted(set(float(x) for x in sizes_usd))
        self.gas_units, self.hook_gas_extra = gas_units, hook_gas_extra
        self.max_lag_blocks, self.next_wait_blocks = max_lag_blocks, next_block_max_wait_blocks
        # head / base fee / ETH-USD cache and the state override are the onchain_quoter's (WETH/USDG pool slot0)
        self.chain = O.Quoter(client, {}, bytecode, self.sizes_usd or [1.0], gas_units, hook_gas_extra, max_lag_blocks,
                              head_refresh_s=head_refresh_s, clock=clock, max_head_wait_s=max_head_wait_s, sleep=sleep)
        self.pending: List[Dict[str, Any]] = []
        self.quote_calls = 0
        self._lock = threading.RLock()

    def head(self) -> Tuple[int, int]:
        return self.chain.head()

    def _call(self, cyc: Cycle, amounts: List[int], head: int) -> Dict[str, Any]:
        """One quoteTriangular eth_call pinned at `head`.  -> {"ok": decoded} or {"status", "revert", "error"}."""
        data = encode_cycle_call(self.graph, cyc, amounts)
        with self._lock:
            self.quote_calls += 1
        try:
            res = self.client.call("eth_call", [{"to": O.STATE_OVERRIDE_ADDR, "data": data}, hex(head), self.chain.override])
        except PermissionError:
            raise
        except Exception as ex:
            msg = str(ex)
            rd = O.revert_data_from_error(msg)
            if rd is None:
                return {"status": ST_ERROR, "error": msg[:200]}
            status, rv = classify_tri_revert(rd, cyc)
            return {"status": status, "revert": rv, "error": msg[:200]}
        dec = decode_triangular_result(res.get("result"))
        if dec is None or len(dec["amounts_out"]) != len(amounts):
            return {"status": ST_ERROR, "error": "MALFORMED_QUOTER_RESULT"}
        return {"ok": dec}

    def quote(self, cyc: Cycle, trigger_block: int, trigger_pool: str, source: str) -> Tuple[str, Dict[str, Any]]:
        started = self.chain.clock()
        with self.chain._lock:
            if self.chain._head is not None and self.chain._head >= trigger_block:
                head, base_fee = self.chain._head, self.chain._base_fee
            else:
                head, base_fee = self.chain._head_locked()
        while head < trigger_block and self.chain.clock() - started < self.chain.max_head_wait_s:
            self.chain.sleep(min(0.05, max(0.0, self.chain.max_head_wait_s - (self.chain.clock() - started))))
            with self.chain._lock:
                head, base_fee = self.chain._head_locked(force=True)
        if head < trigger_block:
            return ST_HEAD_BEHIND, {"head": head, "trigger_block": trigger_block, "error": ST_HEAD_BEHIND}
        if head - trigger_block > self.max_lag_blocks:
            return ST_STALE, {"head": head, "lag_blocks": head - trigger_block}
        eth = self.chain.eth_usd(head)
        if eth is None:
            return ST_ERROR, {"head": head, "error": "ETH_USD_UNAVAILABLE"}
        base = cyc.tokens[0]
        amounts = [O.usd_to_raw(u, base, eth) for u in self.sizes_usd]
        recs = [self.graph.pools[p] for p in cyc.pools]
        hooked_legs = sum(1 for r in recs if r.hooked)
        gas_units = self.gas_units + self.hook_gas_extra * hooked_legs
        gas_usd = gas_units * base_fee / 1e18 * eth
        row: Dict[str, Any] = {
            "trigger_block": trigger_block, "trigger_pool": trigger_pool, "trigger_source": source, "head": head,
            "base": base, "tokens": list(cyc.tokens), "pools": list(cyc.pools),
            "venues": [r.venue for r in recs], "venue_combo": "+".join(r.venue for r in recs),
            "hooked_legs": hooked_legs, "hook_gas_not_modeled": hooked_legs > 0 and self.hook_gas_extra == 0,
            "v2_fee_assumed": any(bool(r.info.get("v2_fee_assumed")) for r in recs),
            "v2_fee_assumed_legs": [bool(r.info.get("v2_fee_assumed")) for r in recs],
            "v2_fee_source_legs": [r.info.get("v2_fee_source", "ASSUMED" if r.info.get("v2_fee_assumed") else "VERIFIED")
                                   if r.venue == "v2" else None for r in recs],
            "v2_fee_inferred_legs": [bool(r.info.get("v2_fee_source") == "INFERRED") for r in recs],
            "eth_usd": eth, "base_fee_wei": base_fee, "gas_units": gas_units, "gas_usd": gas_usd,
            "gas_note": "ESTIMATE（2 腿 MEDIAN_GAS_USED x 1.5，未实测 3 腿）", "rpc_calls_quoter": 1,
            "still_positive_next_block": None, "next_block_gross_usd": None,
            "next_block_net_usd": None, "scope": "THEORETICAL"}
        r = self._call(cyc, amounts, head)
        if "ok" not in r:
            row.update({"status": r["status"], "error": r.get("error"), "revert": r.get("revert"),
                        "gross_usd": None, "net_usd": None, "best": None, "sizes": []})
            return r["status"], row
        dec = r["ok"]
        sizes = []
        for usd, a_in, a_out in zip(self.sizes_usd, amounts, dec["amounts_out"]):
            ok = a_out > 0
            sizes.append({"size_usd": usd, "amount_in": a_in, "amount_out": a_out,
                          "profit_raw": (a_out - a_in) if ok else None,
                          "profit_usd": O.raw_to_usd(a_out - a_in, base, eth) if ok else None})
        best_in, best_out = dec["best_amount_in"], dec["best_amount_out"]
        gross = O.raw_to_usd(best_out - best_in, base, eth)
        row.update({"status": ST_QUOTED, "error": None, "revert": None, "sizes": sizes,
                    "best": {"amount_in": best_in, "amount_out": best_out, "gross_raw": best_out - best_in,
                             "size_usd": next((s["size_usd"] for s in sizes if s["amount_in"] == best_in), None)},
                    "gross_usd": gross, "net_usd": gross - gas_usd})
        if gross > 0:
            with self._lock:
                self.pending.append({"row": row, "cyc": cyc, "head": head, "amount_in": best_in})
            row["_pending"] = True
        return ST_QUOTED, row

    def service_pending(self, final: bool = False) -> List[Dict[str, Any]]:
        """Re-quote positive rows (the best amount only, ONE call) at a later head (>= quoted head + 1)."""
        done: List[Dict[str, Any]] = []
        with self._lock:
            if not self.pending:
                return done
            todo, self.pending = self.pending, []
        head = None if final else self.head()[0]
        keep = []
        for p in todo:
            row = p["row"]
            if final or head is None:
                row["next_block_note"] = "UNRESOLVED_AT_SHUTDOWN"
                done.append(row)
            elif head <= p["head"]:
                keep.append(p)
            elif head < row.get("trigger_block", 0):
                keep.append(p)
            elif head - p["head"] > self.next_wait_blocks:
                row["next_block_note"] = "NEXT_BLOCK_TOO_LATE"
                done.append(row)
            else:
                r = self._call(p["cyc"], [p["amount_in"]], head)
                row["next_head"] = head
                row["rpc_calls_quoter"] += 1
                if "ok" not in r or not r["ok"]["amounts_out"] or r["ok"]["amounts_out"][0] == 0:
                    row["next_block_note"] = "NEXT_BLOCK_QUOTE_FAILED"
                else:
                    next_out = r["ok"]["amounts_out"][0]
                    next_gross = O.raw_to_usd(next_out - p["amount_in"], row["base"], row["eth_usd"])
                    next_net = next_gross - row["gas_usd"]
                    row["next_block_gross_usd"] = next_gross
                    row["next_block_net_usd"] = next_net
                    row["still_positive_next_block"] = next_net > 0
                done.append(row)
        if keep:
            with self._lock:
                self.pending.extend(keep)
        for r in done:
            r.pop("_pending", None)
        return done


# ----------------------------------------------------------------------------- stats / scheduler
class TriStats:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.triggers: Counter = Counter()          # by source: DECISIONS / SWEEP
        self.trigger_status: Counter = Counter()    # trigger-level drops: PAUSED_*, POOL_NOT_IN_GRAPH, NO_CYCLES
        self.cycles_enumerated = 0
        self.status: Counter = Counter()            # cycle-level
        self.cycles_sent = 0                        # cycles that reached the quoter RPC
        self.v2_fee_inferred_rows = 0
        self.v2_fee_assumed_rows = 0
        self.hook_reasons: Counter = Counter()
        self.skip_other: Counter = Counter()
        self.records_seen = 0
        self.enumerated_eligible = 0
        self.minute = Counter()

    def to_dict(self, client: O.MeteredClient, pacer: O.Pacer, follower: Optional[O.DecisionFollower],
                tq: TriQuoter, graph: Graph, elapsed: float) -> Dict[str, Any]:
        with self.lock:
            hook_top = [{"hook_address": k[0], "hook_selector": k[1], "inner_reason_selector": k[2], "rows": v}
                        for k, v in self.hook_reasons.most_common(20)]
            d = {"triggers_total": sum(self.triggers.values()), "triggers_by_source": dict(self.triggers),
                 "trigger_status": dict(self.trigger_status), "cycles_enumerated": self.cycles_enumerated,
                 "enumerated_eligible": self.enumerated_eligible,
                 "cycles_sent": self.cycles_sent, "quoted_total": self.status[ST_QUOTED], "by_status": dict(self.status),
                 "coverage_cycles": self.status[ST_QUOTED] / self.enumerated_eligible if self.enumerated_eligible else None,
                 "drop_share_of_enumerated": {s: self.status[s] / self.cycles_enumerated if self.cycles_enumerated else None
                                               for s in (ST_STALE, ST_SUPERSEDED, ST_THROTTLED, ST_HEAD_BEHIND)},
                 "status_minute_series": dict(self.minute),
                 "records_seen": self.records_seen, "skip_other": dict(self.skip_other),
                 "hook_revert_top20": hook_top, "hook_revert_label": HOOK_REVERT_LABEL}
            d["v2_fee_inferred_rows"] = self.v2_fee_inferred_rows
            d["v2_fee_assumed_rows"] = self.v2_fee_assumed_rows
        calls = client.total()
        d.update({"quote_calls": tq.quote_calls,
                  "calls_per_cycle": (tq.quote_calls / self.cycles_sent) if self.cycles_sent else None,
                  "rpc_calls": dict(client.calls), "rpc_calls_total": calls, "rpc_http": client.retry_stats(),
                  "elapsed_s": elapsed, "actual_rps": (calls / elapsed) if elapsed > 0 else None,
                  "pause_resume_events": pacer.events, "last_lag_s": pacer.last_lag_s,
                  "decisions_bad_lines": follower.bad_lines if follower else 0,
                  "decisions_file_switches": follower.switches if follower else 0, "graph": graph.stats(),
                  "gas_units_tri": tq.gas_units, "hook_gas_extra": tq.hook_gas_extra,
                  "bytecode_sha256": hashlib.sha256(bytes.fromhex(tq.bytecode.removeprefix("0x"))).hexdigest(),
                  "estimated_rps_for_coverage": {str(p): (self.cycles_enumerated / max(elapsed, 1e-9)) * p *
                                                   (tq.quote_calls / self.cycles_sent if self.cycles_sent else 1.0)
                                                   for p in (0.5, 0.8, 0.9, 0.95)},
                  "coverage_estimate_label": "ESTIMATE; assumes observed calls_per_cycle and arrival rate remain constant",
                  "note": "金额均为理论值（eth_call 精确报价，未外推）；gas 为 ESTIMATE（2 腿中位 x 1.5）；hook gas 未建模时见行内 hook_gas_not_modeled"})
        return d


class TriScheduler:
    """enqueue_trigger (no RPC except the cached head): pause -> enumerate -> per cycle DUP -> THROTTLED_CYCLE -> STALE ->
    insert (queue keeps ONE trigger per cycle: a newer one SUPERSEDES the older).  work_one: newest queued cycle,
    re-check STALE and the rate budget, quote, write."""

    def __init__(self, tq: TriQuoter, bucket: O.TokenBucket, stats: TriStats, writer: Optional[O.RowWriter],
                 bases: List[str], max_z: int = 5, max_cycles_per_trigger: int = 12, cycle_min_interval_blocks: int = 10,
                 max_queue_wait_s: float = 2.0, last_quoted_limit: int = 200000):
        self.tq, self.bucket, self.stats, self.writer = tq, bucket, stats, writer
        self.bases, self.max_z, self.max_cycles = bases, max_z, max_cycles_per_trigger
        self.min_interval, self.max_queue_wait_s = cycle_min_interval_blocks, max_queue_wait_s
        self.last_quoted_limit = max(1, last_quoted_limit)
        self.seen: set = set()                      # (cycle key, trigger block)
        self.seen_max_block = -1
        self.queue: Dict[Tuple, Dict[str, Any]] = {}
        self.last_quoted: Dict[Tuple, int] = {}
        self.state = "RUN"
        self.lock = threading.Lock()

    def _remember_quoted(self, key: Tuple, block: int) -> None:
        with self.lock:
            self.last_quoted.pop(key, None)  # refresh insertion order when a cycle is quoted again
            self.last_quoted[key] = block
            if len(self.last_quoted) > self.last_quoted_limit:
                self.last_quoted.pop(next(iter(self.last_quoted)))

    def _dup(self, key: Tuple, block: int) -> bool:
        k = (key, block)
        if k in self.seen:
            return True
        self.seen.add(k)
        if block > self.seen_max_block:
            self.seen_max_block = block
            self.seen = {x for x in self.seen if x[1] >= block - 8}
        return False

    def enqueue_trigger(self, pool: str, block: int, source: str, pacer_state: str) -> None:
        self.state = pacer_state
        st = self.stats
        with st.lock:
            st.triggers[source] += 1
        if pacer_state != "RUN":
            with st.lock:
                st.trigger_status[pacer_state] += 1
            return
        cycles = enumerate_cycles(self.tq.graph, pool, self.bases, self.max_z, self.max_cycles)
        minute = time.strftime("%Y-%m-%dT%H:%M", time.gmtime())
        if not cycles:
            with st.lock:
                st.trigger_status["POOL_NOT_IN_GRAPH" if pool.lower() not in self.tq.graph.pools else "NO_CYCLES"] += 1
            return
        with st.lock:
            st.cycles_enumerated += len(cycles)
        head, _ = self.tq.head()
        for cyc in cycles:
            key = cyc.key
            if self._dup(key, block):
                with st.lock:
                    st.status[ST_DUP] += 1
                    st.minute[minute + ":DUP"] += 1
                continue
            with self.lock:
                last = self.last_quoted.get(key)
            if last is not None and block - last < self.min_interval:
                with st.lock:
                    st.status[ST_THROTTLED] += 1
                    st.minute[minute + ":" + ST_THROTTLED] += 1
                continue
            if head - block > self.tq.max_lag_blocks:
                with st.lock:
                    st.status[ST_STALE] += 1
                    st.minute[minute + ":" + ST_STALE] += 1
                continue
            with self.lock:
                old = self.queue.pop(key, None)         # re-insert: dict order == arrival order
                self.queue[key] = {"cyc": cyc, "block": block, "pool": pool.lower(), "source": source}
            with st.lock:
                st.enumerated_eligible += 1
            if old is not None:
                with st.lock:
                    st.status[ST_SUPERSEDED] += 1
                    st.minute[minute + ":" + ST_SUPERSEDED] += 1

    def pending_count(self) -> int:
        with self.lock:
            return len(self.queue)

    def work_one(self) -> bool:
        if self.state != "RUN":
            return False
        with self.lock:
            if not self.queue:
                return False
            key = max(self.queue, key=lambda k: self.queue[k]["block"])
            item = self.queue.pop(key)
        st, block = self.stats, item["block"]
        head, _ = self.tq.head()
        if head - block > self.tq.max_lag_blocks:
            with st.lock:
                st.status[ST_STALE] += 1
                st.minute[time.strftime("%Y-%m-%dT%H:%M", time.gmtime()) + ":" + ST_STALE] += 1
            return True
        if self.bucket.wait_time(2) > self.max_queue_wait_s:
            with st.lock:
                st.status[ST_RATE] += 1
                st.minute[time.strftime("%Y-%m-%dT%H:%M", time.gmtime()) + ":" + ST_RATE] += 1
            return True
        self._remember_quoted(key, block)
        try:
            status, row = self.tq.quote(item["cyc"], block, item["pool"], item["source"])
        except PermissionError:
            raise
        except Exception as ex:
            status, row = ST_ERROR, {"error": "QUOTE_EXCEPTION:" + str(ex)[:150]}
        with st.lock:
            st.status[status] += 1
            if status == ST_QUOTED:
                st.v2_fee_inferred_rows += int(any(row.get("v2_fee_inferred_legs") or []))
                st.v2_fee_assumed_rows += int(bool(row.get("v2_fee_assumed")))
            st.minute[time.strftime("%Y-%m-%dT%H:%M", time.gmtime()) + ":" + status] += 1
            if status != ST_STALE and "head" in row and row.get("rpc_calls_quoter"):
                st.cycles_sent += 1
            hk = hook_revert_of(row.get("revert"))
            if hk:
                st.hook_reasons[(hk.get("hook_address"), hk.get("hook_selector"), hk.get("inner_reason_selector"))] += 1
        row = dict(row)
        cyc = item["cyc"]
        row.setdefault("trigger_block", block)
        row.setdefault("pools", list(cyc.pools))
        row.setdefault("tokens", list(cyc.tokens))
        row["status"] = status
        if row.get("_pending"):
            return True                                  # written once the next-block repricing resolves it
        if self.writer:
            self.writer.write(row)
        return True

    def drain_leftovers(self) -> None:
        with self.lock:
            left, self.queue = list(self.queue.values()), {}
        with self.stats.lock:
            self.stats.status[ST_PENDING_END] += len(left)


# ----------------------------------------------------------------------------- driver
def run(cfg: Dict[str, Any], client_inner: Any, follower: O.DecisionFollower, bytecode: str, graph: Graph,
        out_path: Path, stats_path: Path, sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
        max_loops: Optional[int] = None) -> Dict[str, Any]:
    """cfg["workers"] > 0: quote threads sharing the global bucket; 0: the main loop quotes synchronously (tests)."""
    bucket = O.TokenBucket(cfg["max_rps"], clock=clock, sleep=sleep)
    if callable(client_inner) and not hasattr(client_inner, "call"):
        client = O.MeteredClient(client_inner(bucket), bucket, take=False)
    else:
        client = O.MeteredClient(client_inner, bucket)
    pacer = O.Pacer(bucket, client, cfg["max_rps"], cfg["quiet_rps"], cfg.get("quiet_file"), cfg.get("pause_file"),
                    cfg["pause_lag_s"], cfg["health_interval_s"], clock=clock, wall=wall)
    tq = TriQuoter(client, graph, bytecode, cfg["sizes_usd"], cfg["gas_units"], cfg["hook_gas_extra"], cfg["max_lag_blocks"],
                   head_refresh_s=cfg.get("head_refresh_s", 0.2), clock=clock,
                   max_head_wait_s=cfg.get("max_head_wait_s", 2.0), sleep=sleep)
    tq.bytecode = bytecode
    stats, writer = TriStats(), O.RowWriter(out_path)
    sched = TriScheduler(tq, bucket, stats, writer, cfg["bases"], cfg.get("max_z", 5), cfg.get("max_cycles_per_trigger", 12),
                         cfg.get("cycle_min_interval_blocks", 10), cfg.get("max_queue_wait_s", 2.0))
    stop_file = cfg.get("stop_file")
    halt = threading.Event()
    workers = int(cfg.get("workers", 0))
    sweep_every, sweep_k = int(cfg.get("sweep_interval_blocks", 300)), int(cfg.get("sweep_top_k", 50))
    last_sweep: Optional[int] = None

    def worker() -> None:
        while not halt.is_set():
            try:
                did = sched.work_one()
            except Exception:
                with stats.lock:
                    stats.skip_other["WORKER_ERROR"] += 1
                did = False
            if not did:
                time.sleep(0.01)
    threads = [threading.Thread(target=worker, daemon=True) for _ in range(workers)]
    for t in threads:
        t.start()
    t_start = t_stats = clock()
    loops, stopped = 0, "MAX_LOOPS"
    try:
        while max_loops is None or loops < max_loops:
            loops += 1
            if stop_file and Path(stop_file).exists():
                stopped = "STOP_FILE"
                break
            state = pacer.tick()
            sched.state = state
            recs = follower.poll()
            for rec in recs:
                state = pacer.tick()
                with stats.lock:
                    stats.records_seen += 1
                b, p = rec.get("block"), rec.get("pool")
                if rec.get("applied") is True and isinstance(b, int) and not isinstance(b, bool) and isinstance(p, str) and p:
                    sched.enqueue_trigger(p.lower(), b, "DECISIONS", state)
            if sweep_every > 0 and state == "RUN":
                try:
                    head, _ = tq.head()
                    if last_sweep is None or head - last_sweep >= sweep_every:
                        last_sweep = head
                        for p in graph.top_pools(sweep_k):
                            sched.enqueue_trigger(p, head, "SWEEP", state)
                except Exception:
                    with stats.lock:
                        stats.skip_other["SWEEP_ERROR"] += 1
            if workers == 0:
                while sched.work_one():
                    pass
            if state == "RUN" and tq.pending:
                try:
                    for row in tq.service_pending():
                        row["status"] = ST_QUOTED
                        writer.write(row)
                except Exception:
                    with stats.lock:
                        stats.skip_other["PENDING_ERROR"] += 1
            if clock() - t_stats >= 10.0:
                t_stats = clock()
                O.write_stats(stats_path, stats.to_dict(client, pacer, follower, tq, graph, clock() - t_start))
            if not recs:
                sleep(cfg.get("idle_sleep_s", 0.05))
        halt.set()
        for t in threads:
            t.join(timeout=5.0)
        sched.drain_leftovers()
        for row in tq.service_pending(final=True):
            row["status"] = ST_QUOTED
            writer.write(row)
    finally:
        halt.set()
        writer.close()
    d = stats.to_dict(client, pacer, follower, tq, graph, clock() - t_start)
    d["stopped_by"] = stopped
    O.write_stats(stats_path, d)
    return d


def load_tri_bytecode(path: Optional[Path], expected_sha256: Optional[str] = None) -> str:
    """TriangularQuoter runtime hex: --quoter-bytecode-file, else RH_BYTECODE_DIR/TriangularQuoter.bin-runtime.hex, else
    solc (tools.triangular_quote.get_triangular_quoter_bytecode; the node has no solc, so provide the file there)."""
    cand = Path(path) if path else None
    if cand is None and os.environ.get("RH_BYTECODE_DIR"):
        c = Path(os.environ["RH_BYTECODE_DIR"]) / "TriangularQuoter.bin-runtime.hex"
        cand = c if c.exists() else None
    if cand is not None:
        s = cand.read_text(encoding="utf-8").strip()
        if not s:
            raise SystemExit(f"empty bytecode file: {cand}")
        code = s.removeprefix("0x")
    else:
        code = get_triangular_quoter_bytecode().removeprefix("0x")
    actual = hashlib.sha256(bytes.fromhex(code)).hexdigest()
    if expected_sha256 and actual.lower() != expected_sha256.lower().removeprefix("0x"):
        raise SystemExit(f"quoter bytecode sha256 mismatch: expected={expected_sha256} actual={actual}")
    return "0x" + code


def parse_bases(s: str) -> List[str]:
    out = []
    for n in s.split(","):
        n = n.strip().upper()
        if n:
            if n not in BASE_NAMES:
                raise SystemExit(f"unknown base {n}; choose from {sorted(BASE_NAMES)}")
            out.append(BASE_NAMES[n])
    return out


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Read-only live triangular-cycle scanner (exact TriangularQuoter eth_call)")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--decisions", type=str, help="decisions.jsonl being written by the engine (tailed)")
    g.add_argument("--follow-glob", type=str, help="glob, e.g. '/data/census_p3as*/eng/decisions.jsonl' (newest wins)")
    p.add_argument("--from-start", action="store_true")
    p.add_argument("--watchlist", type=Path, default=None)
    p.add_argument("--registry", type=Path, default=None)
    p.add_argument("--rpc", type=str, default="http://127.0.0.1:8547")
    p.add_argument("--max-rps", type=float, default=50.0, help="total RPC calls/s, all methods (side channels total <= 150)")
    p.add_argument("--quiet-rps", type=float, default=10.0)
    p.add_argument("--quiet-file", type=Path, default=Path("/data/census_work/ONCHAIN_QUIET"))
    p.add_argument("--pause-file", type=Path, default=Path("/data/census_work/ONCHAIN_PAUSE"))
    p.add_argument("--pause-lag-s", type=float, default=2.0)
    p.add_argument("--health-interval-s", type=float, default=10.0)
    p.add_argument("--sizes-usd", type=str, default="30,100,300,1000,3000")
    p.add_argument("--out", type=Path, required=True, help="tri_quotes.jsonl.gz (tri_stats.json goes next to it)")
    p.add_argument("--stop-file", type=Path, default=None)
    p.add_argument("--max-lag-blocks", type=int, default=20)
    p.add_argument("--max-head-wait-s", type=float, default=2.0)
    p.add_argument("--gas-units-tri", type=int, default=GAS_UNITS_TRI_DEFAULT,
                   help="ESTIMATE: 2-leg MEDIAN_GAS_USED (tools/stock_token_radar_engine.py:105) x 1.5")
    p.add_argument("--hook-gas-extra", type=int, default=0, help="extra gas PER hooked leg (0 = hook gas NOT modeled)")
    p.add_argument("--v2-fee-bps", type=int, default=0, help="assumed V2 fee when the registry has none (0 = drop such V2 pools)")
    p.add_argument("--v2-fee-file", type=Path, default=None, help="pool fee JSON emitted by tri_assumed_verify.py; overrides per-pool")
    p.add_argument("--bases", type=str, default="USDG,WETH")
    p.add_argument("--max-pools-per-pair", type=int, default=3)
    p.add_argument("--max-z", type=int, default=5)
    p.add_argument("--max-cycles-per-trigger", type=int, default=12)
    p.add_argument("--cycle-min-interval-blocks", type=int, default=10)
    p.add_argument("--sweep-interval-blocks", type=int, default=300)
    p.add_argument("--sweep-top-k", type=int, default=50)
    p.add_argument("--workers", type=int, default=2, help="quote threads sharing the global token bucket")
    p.add_argument("--max-queue-wait-s", type=float, default=2.0)
    p.add_argument("--quoter-bytecode-file", type=Path, default=None,
                   help="precompiled TriangularQuoter runtime hex (solc 0.8.26 --optimize --bin-runtime); node has no solc")
    p.add_argument("--quoter-bytecode-sha256", type=str, default=None)
    return p.parse_args(argv)


def main(argv=None) -> int:
    a = parse_args(argv)
    from tools.chain_census.collect import HttpRpcClient, set_low_process_priority
    set_low_process_priority(19)
    meta = load_graph_meta(a.watchlist, a.registry)
    if not meta:
        raise SystemExit("no pool metadata: give --watchlist and/or --registry")
    fee_table = json.loads(a.v2_fee_file.read_text(encoding="utf-8")) if a.v2_fee_file else None
    if fee_table and "fee_table" in fee_table:
        fee_table = fee_table["fee_table"]
    graph = build_graph(meta, a.max_pools_per_pair, a.v2_fee_bps, fee_table)
    if not graph.pools:
        raise SystemExit("empty pool graph (no RESOLVED pools with known fee/venue)")
    cfg = {"max_rps": a.max_rps, "quiet_rps": a.quiet_rps, "quiet_file": a.quiet_file, "pause_file": a.pause_file,
           "pause_lag_s": a.pause_lag_s, "health_interval_s": a.health_interval_s, "max_head_wait_s": a.max_head_wait_s,
           "sizes_usd": [float(x) for x in a.sizes_usd.split(",") if x.strip()], "stop_file": a.stop_file,
           "max_lag_blocks": a.max_lag_blocks, "gas_units": a.gas_units_tri, "hook_gas_extra": a.hook_gas_extra,
           "bases": parse_bases(a.bases), "max_z": a.max_z, "max_cycles_per_trigger": a.max_cycles_per_trigger,
           "cycle_min_interval_blocks": a.cycle_min_interval_blocks, "sweep_interval_blocks": a.sweep_interval_blocks,
           "sweep_top_k": a.sweep_top_k, "workers": a.workers, "max_queue_wait_s": a.max_queue_wait_s}

    def inner(bucket):          # every HTTP attempt, retries included, draws from the global bucket
        return HttpRpcClient(a.rpc, O.BucketLimiter(bucket), timeout_sec=10.0)
    follower = O.DecisionFollower(a.follow_glob or a.decisions, from_start=a.from_start)
    stats_path = a.out.with_name("tri_stats.json")
    d = run(cfg, inner, follower, load_tri_bytecode(a.quoter_bytecode_file, a.quoter_bytecode_sha256), graph, a.out, stats_path)
    print(f"tri_scanner stopped by {d['stopped_by']}: quoted={d['quoted_total']} cycles_enumerated={d['cycles_enumerated']} "
          f"rps={d['actual_rps']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
