#!/usr/bin/env python3
"""
tools/chain_census/chainwide.py: "全链已实现套利（对手侧，模型无关）" report section.

Ground truth of the realized cyclic arbitrage on the whole chain in the collection window, independent of our quote
model.  Only receipt-CONFIRMED + CONFIRMED_SINK incumbents are used (other statuses stay listed separately by the
gap waterfall).  Dimensions that can overlap (legs, hooked, venue combo, cycle token, principals) are each reported on
their own and must NOT be added across dimensions.  Nothing is extrapolated; n<20 is DEGENERATE.

Value convention: gross = receipt-confirmed net inflow in USD; gas = gasUsed*effectiveGasPrice*ETH/USD (txmeta);
net = gross - gas (only where both are known; gas-unknown txs are counted).  Shares/concentration use the per-tx value
"net where gas is known, else gross" (gas_unknown is reported).
"""

from __future__ import annotations

import bisect
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

CONFIRMED = ("CONFIRMED", "CONFIRMED_SINK")


def venue_class(meta: Optional[Dict[str, Any]]) -> str:
    """Normalised venue label of a pool from its metadata `venue` (+ hooks): v2 / v3 / v4 / v4-hooked / algebra / ..."""
    if not meta:
        return "unknown"
    v = str(meta.get("venue") or "").lower()
    hooks = str(meta.get("hooks") or "0x" + "0" * 40).lower()
    if "v4" in v:
        return "v4-hooked" if hooks not in ("", "0x", "0x" + "0" * 40) else "v4"
    if "algebra" in v or "camelot" in v:
        return "algebra"
    if "v2" in v:
        return "v2"
    if "v3" in v or "ramses" in v or "pancake" in v or "slipstream" in v:
        return "v3"
    return v or "unknown"


def venue_combo(leg_classes: List[str]) -> str:
    return "+".join(sorted(set(leg_classes))) if leg_classes else "unknown"


def _leg_bucket(n: int) -> str:
    return "2" if n <= 2 else ("3" if n == 3 else "4+")


def _usd_gas(x: Dict[str, Any], txmeta: Dict[str, Dict[str, Any]], eth_usd: Optional[float]):
    from tools.chain_census.report import gas_usd_of
    return x.get("gross_profit_usd"), gas_usd_of(txmeta.get((x.get("tx_hash") or "").lower()), eth_usd)


def _agg() -> Dict[str, Any]:
    return {"count": 0, "gross_usd": 0.0, "gross_null": 0, "gas_usd": 0.0, "gas_unknown": 0, "net_usd": 0.0, "net_n": 0,
            "value_usd": 0.0}


def _add(a: Dict[str, Any], g: Optional[float], gas: Optional[float]) -> None:
    a["count"] += 1
    if g is None:
        a["gross_null"] += 1
    else:
        a["gross_usd"] += g
    if gas is None:
        a["gas_unknown"] += 1
    else:
        a["gas_usd"] += gas
    if g is not None:
        a["value_usd"] += g - (gas or 0.0)               # net where gas is known, else gross
    if g is not None and gas is not None:
        a["net_usd"] += g - gas
        a["net_n"] += 1


def _top(groups: Dict[str, Dict[str, Any]], total_net: float, total_value: float, n: int = 10, key_name: str = "key") -> List[Dict[str, Any]]:
    """Top-n groups ranked by value (net where gas is known, else gross), then count, then key.  net_share = net / total
    net (gas-known txs only); value_share = value / total value."""
    rows = sorted(groups.items(), key=lambda kv: (-kv[1]["value_usd"], -kv[1]["count"], kv[0]))[:n]
    return [dict(v, **{key_name: k}, net_share=(v["net_usd"] / total_net) if total_net > 0 else None,
                 value_share=(v["value_usd"] / total_value) if total_value > 0 else None) for k, v in rows]


def hourly_series(items: List[Tuple[int, Optional[float], Optional[float]]], block_times: Dict[int, float],
                  bucket_seconds: float) -> Dict[str, Any]:
    """items: (block, gross, gas).  Every bucket first..last is emitted (empty = zeros); the trailing bucket shorter than
    bucket_seconds is `partial` (with its seconds) and kept out of the median/worst/best."""
    if not block_times:
        return {"available": False}
    known = sorted(block_times)
    t0, t_last = min(block_times.values()), max(block_times.values())

    def bucket(b: int) -> Optional[int]:
        t = block_times.get(b)
        if t is None:
            i = bisect.bisect_right(known, b) - 1
            if i < 0:
                return None
            t = block_times[known[i]]
        return int((t - t0) // bucket_seconds)
    last_k = int((t_last - t0) // bucket_seconds)
    rows = {k: dict(_agg(), bucket=k, partial=False) for k in range(last_k + 1)}
    for b, g, gas in items:
        k = bucket(b)
        if k is not None and k in rows:
            _add(rows[k], g, gas)
    span = t_last - (t0 + last_k * bucket_seconds)
    if span < bucket_seconds:
        rows[last_k]["partial"], rows[last_k]["seconds"] = True, span
    allr = [rows[k] for k in sorted(rows)]
    full = [r for r in allr if not r["partial"]]
    vals = sorted(full, key=lambda r: r["value_usd"])
    return {"available": True, "bucket_seconds": bucket_seconds, "buckets": allr, "n_full_buckets": len(full),
            "partial_bucket": next((r for r in allr if r["partial"]), None),
            "median_bucket": vals[(len(vals) - 1) // 2] if vals else None,
            "worst_bucket": vals[0] if vals else None, "best_bucket": vals[-1] if vals else None}


def tail_robustness(conc: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Value left after removing the top-5 txs (overall and within the hooked subset) and how many of the overall top-5 are hooked."""
    def ex5(items):
        v = sorted((i["value"] for i in items), reverse=True)
        return {"n": len(v), "total_usd": sum(v), "top5_usd": sum(v[:5]), "ex_top5_total_usd": sum(v[5:]),
                "ex_top5_share_of_total": (sum(v[5:]) / sum(v)) if sum(v) > 0 else None}
    top5 = sorted(conc, key=lambda i: -i["value"])[:5]
    return {"all": ex5(conc), "hooked": ex5([i for i in conc if i["hooked"]]),
            "top5_overall_hooked_count": sum(1 for i in top5 if i["hooked"]), "top5_overall_n": len(top5)}


def build_chainwide(attr: Optional[Dict[str, Any]], txmeta: Optional[Dict[str, Dict[str, Any]]], eth_usd: Optional[float],
                    block_times: Dict[int, float], bucket_seconds: float,
                    waterfall: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from tools.chain_census.report import concentration
    if not attr or not attr.get("incumbents"):
        return {"available": False}
    txmeta = {k.lower(): v for k, v in (txmeta or {}).items()}
    conf = [x for x in attr["incumbents"] if (x.get("validation") or {}).get("status") in CONFIRMED]
    total = _agg()
    by_legs: Dict[str, Dict[str, Any]] = defaultdict(_agg)
    by_hook: Dict[str, Dict[str, Any]] = defaultdict(_agg)
    by_venue: Dict[str, Dict[str, Any]] = defaultdict(_agg)
    by_token: Dict[str, Dict[str, Any]] = defaultdict(_agg)
    by_to: Dict[str, Dict[str, Any]] = defaultdict(_agg)
    by_from: Dict[str, Dict[str, Any]] = defaultdict(_agg)
    items, conc = [], []
    for x in conf:
        g, gas = _usd_gas(x, txmeta, eth_usd)
        _add(total, g, gas)
        n = x.get("swap_count") or len(x.get("pools") or [])
        _add(by_legs[_leg_bucket(n)], g, gas)
        _add(by_hook["touches_hooked_v4" if x.get("touches_hooked") else "no_hooked_v4"], g, gas)
        _add(by_venue[x.get("venue_combo") or "unknown"], g, gas)
        _add(by_token[(x.get("cycle_token") or "unknown").lower()], g, gas)
        _add(by_to[(x.get("invoker_to") or "unknown").lower()], g, gas)
        _add(by_from[(x.get("invoker_from") or "unknown").lower()], g, gas)
        items.append((x.get("block_number"), g, gas))
        if g is not None:
            conc.append({"tx": x.get("tx_hash"), "from": (x.get("invoker_from") or "").lower(), "value": g - (gas or 0.0),
                         "gas_known": gas is not None, "hooked": bool(x.get("touches_hooked"))})
    tn = total["net_usd"]
    tv = total["value_usd"]
    n = total["count"]
    deg = n < 20
    comp = (waterfall or {}).get("comparable_denominator") or {}
    classes = {c["class"]: c for c in (waterfall or {}).get("classes", [])}
    ratio = lambda v: (v / tn) if tn > 0 else None
    link = {"note": "我方口径衔接：差距瀑布类 4/5/6 的对手净额占本节合计净额之比（同一批 CONFIRMED+CONFIRMED_SINK 对手，类互斥）",
            "class4_matched_net_over_total": ratio(classes.get("comparable_matched", {}).get("net_usd", 0.0)) if classes else None,
            "class5_intra_block_net_over_total": ratio(classes.get("intra_block_neutralised", {}).get("net_usd", 0.0)) if classes else None,
            "class6_unknown_net_over_total": ratio(classes.get("unknown", {}).get("net_usd", 0.0)) if classes else None,
            "classes_4_5_6_net_over_total": ratio(comp.get("net_usd", 0.0)) if comp else None}
    sec = {
        "available": True, "degenerate": deg, "statuses_used": list(CONFIRMED), "total": total,
        "hourly": hourly_series(items, block_times, bucket_seconds),
        "by_legs": {k: by_legs[k] for k in ("2", "3", "4+") if k in by_legs},
        "by_hooked": dict(by_hook), "by_venue_combo": dict(sorted(by_venue.items())),
        "top10_cycle_tokens": _top(by_token, tn, tv, key_name="token"),
        "top10_tx_to": _top(by_to, tn, tv, key_name="to"), "top10_tx_from": _top(by_from, tn, tv, key_name="from"),
        "concentration": concentration(conc),
        "concentration_hooked": concentration([i for i in conc if i["hooked"]]),
        "concentration_non_hooked": concentration([i for i in conc if not i["hooked"]]),
        "tail_robustness": tail_robustness(conc),
        "link_to_our_scope": link,
        "dimension_note": "腿数/hooked/venue 组合/环路币/主体为相互重叠的维度，分别给出，不得跨维度相加。不外推。",
    }
    tag = "DEGENERATE(n<20) " if deg else ""
    sec["conclusion"] = (f"{tag}窗口内回执确认的全链环路套利 {n} 笔：毛利 {total['gross_usd']:.6g} USD，gas {total['gas_usd']:.6g} USD"
                         f"（{total['gas_unknown']} 笔 gas 未知），净利 {tn:.6g} USD（仅毛利与 gas 均已知的 {total['net_n']} 笔）；未外推。")
    return sec


def render_md(sec: Dict[str, Any]) -> List[str]:
    if not sec.get("available"):
        return ["", "## 全链已实现套利（对手侧，模型无关）", "无对手交易输出（需 attribution 的 incumbents）。"]
    L = ["", "## 全链已实现套利（对手侧，模型无关）", sec["conclusion"], f"- {sec['dimension_note']}"]
    h = sec["hourly"]
    if h.get("available"):
        L.append(f"- 按时间桶: {len(h['buckets'])} 个（{h['bucket_seconds']}s，完整桶 {h['n_full_buckets']}），中位桶 {h['median_bucket']}，最差桶 {h['worst_bucket']}，尾部 partial {h['partial_bucket']}")
    L.append(f"- 腿数: { {k: (v['count'], round(v['net_usd'], 6)) for k, v in sec['by_legs'].items()} }；hooked: { {k: (v['count'], round(v['net_usd'], 6)) for k, v in sec['by_hooked'].items()} }")
    L.append(f"- venue 组合: { {k: (v['count'], round(v['net_usd'], 6)) for k, v in sec['by_venue_combo'].items()} }")
    for name, key in (("环路币 Top10", "top10_cycle_tokens"), ("tx.to Top10", "top10_tx_to"), ("tx.from Top10", "top10_tx_from")):
        L.append(f"- {name}: " + "; ".join(f"{r[{'top10_cycle_tokens': 'token', 'top10_tx_to': 'to', 'top10_tx_from': 'from'}[key]]} {r['count']}笔 净{r['net_usd']:.6g} 值{r['value_usd']:.6g} 占比{('%.1f%%' % (r['value_share'] * 100)) if r['value_share'] is not None else 'n/a'}" for r in sec[key]))
    L.append(f"- 集中度（全部）: {sec['concentration']}")
    L.append(f"- 集中度（hooked 子集）: {sec['concentration_hooked']}；（非 hooked）: {sec['concentration_non_hooked']}")
    L.append(f"- 去尾稳健性（去掉前 5 笔后；整体前 5 笔中 hooked 的个数）: {sec['tail_robustness']}")
    L.append(f"- 与我方口径衔接: {sec['link_to_our_scope']}")
    return L
