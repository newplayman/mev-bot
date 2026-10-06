"""Stock vs flow split of on-chain quoter results (used by report.py).

A parked pool (no swaps) is re-quoted positive every N blocks; summing those rows would count one standing
inventory thousands of times.  Pool STATE VERSION = (block, logIndex) of the last Swap / Sync / Mint / Burn /
ModifyLiquidity log touching the pool at or before the quote head, from the window log shards
("PRE_WINDOW" when none).  A positive opportunity is counted ONCE per (cheap, cheap_version, expensive,
expensive_version, direction) with value = max over its quotes.  The DECIDING pool is the one with the OLDER state
version (the one that did not move = the dislocated one; approximation, a price-based choice is not available in the
quote rows).  If the deciding pool kept the same version for >= static_min_blocks while positive (span of the
positive quote heads), or has no touching log in the whole window, its opportunities are STATIC_INVENTORY: reported
as stock (one-time value = max per (pool, version)), never in the flow totals.
"""

from __future__ import annotations

import bisect
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from tools.chain_census.collect import (
    TOPIC_PANCAKE_V3_SWAP, TOPIC_V2_SWAP, TOPIC_V2_SYNC, TOPIC_V3_BURN, TOPIC_V3_MINT, TOPIC_V3_SWAP,
    TOPIC_V4_MODIFY_LIQUIDITY, TOPIC_V4_SWAP)

PRE_WINDOW = "PRE_WINDOW"
TOUCH = frozenset(t.lower() for t in (TOPIC_V2_SYNC, TOPIC_V2_SWAP, TOPIC_V3_SWAP, TOPIC_PANCAKE_V3_SWAP, TOPIC_V3_MINT,
                                      TOPIC_V3_BURN, TOPIC_V4_SWAP, TOPIC_V4_MODIFY_LIQUIDITY))
V4_TOPICS = frozenset(t.lower() for t in (TOPIC_V4_SWAP, TOPIC_V4_MODIFY_LIQUIDITY))
_PRE = (-1, -1)


def _hexint(v: Any) -> Optional[int]:
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    try:
        return int(v, 16)
    except (TypeError, ValueError):
        return None


class PoolVersions:
    def __init__(self, touches: Dict[str, List[Tuple[int, int]]], coverage: Tuple[Optional[int], Optional[int]]):
        self.touches = {p: sorted(set(v)) for p, v in touches.items()}
        self.lo, self.hi = coverage

    def covers(self, head: int) -> bool:
        return self.lo is not None and self.hi is not None and self.lo <= head <= self.hi

    def has_touch(self, pool: str) -> bool:
        return bool(self.touches.get(pool.lower()))

    def version_at(self, pool: str, head: int) -> Tuple[int, int]:
        """(block, logIndex) of the last touching log with block <= head, else the PRE_WINDOW sentinel (-1, -1)."""
        lst = self.touches.get(pool.lower()) or []
        i = bisect.bisect_right(lst, (head, 1 << 62))
        return lst[i - 1] if i else _PRE


def build_pool_versions(shards_dir: Path, pools: Iterable[str]) -> PoolVersions:
    from tools.chain_census.universe import iter_logs_from_shards
    wanted = {p.lower() for p in pools}
    touches: Dict[str, List[Tuple[int, int]]] = defaultdict(list)
    for log in iter_logs_from_shards(shards_dir):
        t = log.get("topics") or []
        if not t or str(t[0]).lower() not in TOUCH:
            continue
        b, li = _hexint(log.get("blockNumber")), _hexint(log.get("logIndex"))
        if b is None or li is None:
            continue
        t0 = str(t[0]).lower()
        pool = str(t[1]).lower() if (t0 in V4_TOPICS and len(t) > 1) else str(log.get("address") or "").lower()
        if pool in wanted:
            touches[pool].append((b, li))
    lo = hi = None
    for f in Path(shards_dir).glob("logs_*_*.jsonl*"):
        m = re.match(r"logs_(\d+)_(\d+)\.jsonl", f.name)
        if m:
            a, z = int(m.group(1)), int(m.group(2))
            lo = a if lo is None else min(lo, a)
            hi = z if hi is None else max(hi, z)
    return PoolVersions(touches, (lo, hi))


def _val(vals: List[float]) -> Dict[str, Any]:
    from tools.chain_census.report import compute_linear_percentile
    return {"items": len(vals), "value_sum_usd": sum(vals), "p50_usd": compute_linear_percentile(vals, 50),
            "p90_usd": compute_linear_percentile(vals, 90)}


def _top(by_pool: Dict[str, List[float]], k: int = 10) -> Dict[str, Any]:
    tot = {p: sum(v) for p, v in by_pool.items()}
    order = sorted(tot.items(), key=lambda x: (-x[1], x[0]))
    s = sum(tot.values())
    return {"top10_pools": [{"pool": p, "value_usd": v, "items": len(by_pool[p])} for p, v in order[:k]],
            "top1_share": (order[0][1] / s) if order and s > 0 else None,
            "top3_share": (sum(v for _, v in order[:3]) / s) if order and s > 0 else None}


def stock_flow(rows: List[Dict[str, Any]], versions: PoolVersions, static_min_blocks: int = 600) -> Dict[str, Any]:
    """rows: QUOTED non-control quote rows.  Only rows with net_usd > 0 matter."""
    pos = [r for r in rows if r.get("status") == "QUOTED" and r.get("category") != "CONTROL"
           and r.get("net_usd") is not None and r["net_usd"] > 0 and isinstance(r.get("head"), int)]
    uncovered = [r for r in pos if not versions.covers(r["head"])]
    pos = [r for r in pos if versions.covers(r["head"])]
    # annotate: versions, deciding pool
    ann = []
    for r in pos:
        c, e = r["pool_cheap"].lower(), r["pool_expensive"].lower()
        vc, ve = versions.version_at(c, r["head"]), versions.version_at(e, r["head"])
        d, vd = (c, vc) if vc <= ve else (e, ve)          # older version = deciding; tie -> cheap
        ann.append({"r": r, "key": (c, vc, e, ve, r.get("direction")), "d": d, "vd": vd})
    groups: Dict[Tuple[str, Tuple[int, int]], List[Dict[str, Any]]] = defaultdict(list)
    for a in ann:
        groups[(a["d"], a["vd"])].append(a)
    static_groups = {}
    for gk, items in groups.items():
        heads = [a["r"]["head"] for a in items]
        span = max(heads) - min(heads)
        never = not versions.has_touch(gk[0])
        if never or span >= static_min_blocks:
            static_groups[gk] = {"span_blocks": span, "never_touched_in_window": never}
    stock_vals: Dict[Tuple[str, Tuple[int, int]], float] = {}
    for gk in static_groups:
        stock_vals[gk] = max(a["r"]["net_usd"] for a in groups[gk])
    flow_items: Dict[Tuple, Dict[str, Any]] = {}
    for a in ann:
        if (a["d"], a["vd"]) in static_groups:
            continue
        cur = flow_items.get(a["key"])
        v = a["r"]["net_usd"]
        if cur is None or v > cur["value"]:
            flow_items[a["key"]] = {"value": v, "d": a["d"]}
    flow_by_pool: Dict[str, List[float]] = defaultdict(list)
    for it in flow_items.values():
        flow_by_pool[it["d"]].append(it["value"])
    stock_by_pool: Dict[str, List[float]] = defaultdict(list)
    for (p, _v), v in stock_vals.items():
        stock_by_pool[p].append(v)
    stock_rows = sum(len(groups[g]) for g in static_groups)
    return {"available": True, "static_min_blocks": static_min_blocks,
            "deciding_pool_rule": "状态版本较旧（较久未动）的那个池；平手取 cheap。近似：行内无价格偏离量",
            "positive_quote_rows": len(pos) + len(uncovered), "uncovered_by_shards_rows": len(uncovered),
            "flow": {**_val([it["value"] for it in flow_items.values()]), **_top(flow_by_pool),
                     "label": "流量：按 (cheap 版本, expensive 版本, 方向) 去重，取最大值；理论值"},
            "stock": {**_val(list(stock_vals.values())), **_top(stock_by_pool), "static_quote_rows": stock_rows,
                      "static_groups": len(static_groups),
                      "label": "STATIC_INVENTORY 存量：一次性价值（取最大），不计入流量；理论值"}}


def stock_flow_cycles(rows: List[Dict[str, Any]], versions: PoolVersions, static_min_blocks: int = 600) -> Dict[str, Any]:
    """Stock vs flow for 3-pool cycles (tri_scanner rows with `pools`, `tokens`, `head`, `net_usd`).  Same rules as
    stock_flow: a positive cycle is counted ONCE per ((pool, version) x 3, token order) with value = max over its quotes;
    the DECIDING pool is the one of the three with the OLDEST state version (ties -> the earliest leg); a deciding
    (pool, version) whose positive quotes span >= static_min_blocks heads, or whose pool never appears in the window logs,
    is STATIC_INVENTORY (stock, one-time value = max per (pool, version)), never in the flow.  `flow_items_detail` holds
    the deduped flow items (value, deciding pool, venue_combo, hooked_legs, tokens) for report breakdowns."""
    pos = [r for r in rows if r.get("status") == "QUOTED" and r.get("net_usd") is not None and r["net_usd"] > 0
           and isinstance(r.get("head"), int) and len(r.get("pools") or []) == 3]
    uncovered = [r for r in pos if not versions.covers(r["head"])]
    pos = [r for r in pos if versions.covers(r["head"])]
    ann = []
    for r in pos:
        pools = [p.lower() for p in r["pools"]]
        vers = [versions.version_at(p, r["head"]) for p in pools]
        i = min(range(3), key=lambda k: (vers[k], k))      # oldest version; tie -> earliest leg
        ann.append({"r": r, "key": (tuple(zip(pools, vers)), tuple(r.get("tokens") or ())), "d": pools[i], "vd": vers[i]})
    groups: Dict[Tuple[str, Tuple[int, int]], List[Dict[str, Any]]] = defaultdict(list)
    for a in ann:
        groups[(a["d"], a["vd"])].append(a)
    static_groups = {}
    for gk, items in groups.items():
        heads = [a["r"]["head"] for a in items]
        span = max(heads) - min(heads)
        never = not versions.has_touch(gk[0])
        if never or span >= static_min_blocks:
            static_groups[gk] = {"span_blocks": span, "never_touched_in_window": never}
    stock_vals = {gk: max(a["r"]["net_usd"] for a in groups[gk]) for gk in static_groups}
    flow_items: Dict[Tuple, Dict[str, Any]] = {}
    for a in ann:
        if (a["d"], a["vd"]) in static_groups:
            continue
        cur = flow_items.get(a["key"])
        v = a["r"]["net_usd"]
        if cur is None or v > cur["value"]:
            flow_items[a["key"]] = {"value": v, "deciding_pool": a["d"], "row": a["r"]}
    flow_by_pool: Dict[str, List[float]] = defaultdict(list)
    for it in flow_items.values():
        flow_by_pool[it["deciding_pool"]].append(it["value"])
    stock_by_pool: Dict[str, List[float]] = defaultdict(list)
    for (p, _v), v in stock_vals.items():
        stock_by_pool[p].append(v)
    detail = [{"value": it["value"], "deciding_pool": it["deciding_pool"], "venue_combo": it["row"].get("venue_combo"),
               "hooked_legs": it["row"].get("hooked_legs"), "tokens": it["row"].get("tokens"), "pools": it["row"]["pools"]}
              for it in flow_items.values()]
    return {"available": True, "static_min_blocks": static_min_blocks,
            "deciding_pool_rule": "三池中状态版本最旧（最久未动）者；平手取靠前的腿。近似：行内无价格偏离量",
            "positive_quote_rows": len(pos) + len(uncovered), "uncovered_by_shards_rows": len(uncovered),
            "flow": {**_val([it["value"] for it in flow_items.values()]), **_top(flow_by_pool),
                     "label": "流量：按 (三池版本, 币序) 去重，取最大值；理论值"},
            "stock": {**_val(list(stock_vals.values())), **_top(stock_by_pool),
                      "static_quote_rows": sum(len(groups[g]) for g in static_groups), "static_groups": len(static_groups),
                      "label": "STATIC_INVENTORY 存量：一次性价值（取最大），不计入流量；理论值"},
            "flow_items_detail": detail}
