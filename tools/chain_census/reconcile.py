#!/usr/bin/env python3
"""
tools/chain_census/reconcile.py: reconciliation of the headline realized-incumbent total across rule-set variants.

Given the SAME incumbents (attribution output, with their stored receipt-validation facts), recompute the
CONFIRMED + CONFIRMED_SINK total under cumulative rule-set steps and attribute the difference:

  S0  old rules:  magnitude (old_rel, old_dust)  + OLD sink rule (same tx.from OR same tx.to >= N)  + baseline meta coverage
  (a) sink rule   -> NEW sink rule (same tx.from >= N headline; same tx.to dedicated-contract tier is separate)
  (b) magnitude   -> NEW tolerance (new_rel, new_dust)
  (c) coverage    -> all incumbents (those decoded only thanks to Initialize-event / non-baseline metadata)

Each step reports the total, its delta and the count delta; the final total is checked against the headline computed
directly from the stored statuses (residual reported).  The fleet-contract tier (CONFIRMED_SINK_CONTRACT) is shown next
to the headline with additive_to_headline=False.

What can and cannot be recomputed (stated in `limitations`): only incumbents whose status came from the magnitude /
sink-evidence logic are re-derived (CONFIRMED, CONFIRMED_SINK, CONFIRMED_SINK_CONTRACT, MAGNITUDE_MISMATCH and sink
candidates downgraded for lack of evidence); AMBIGUOUS / UNCONFIRMED(no inflow) / UNKNOWN* / UNWRAPPED keep their status.
dust_raw needs the cycle token's price and decimals (else the dust floor is 0); the baseline-coverage step needs the
per-incumbent `meta_sources` written by attribution since r3o (older files: that step is skipped).
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

CONFIRMED = ("CONFIRMED", "CONFIRMED_SINK")
CONTRACT_EXCLUSIVITY = 0.80
NOTE_NOT_ADDITIVE = "可与头条相加：否（不同证据档）"


def _n_of(x: Dict[str, Any]) -> Optional[Tuple[str, int, List[Dict[str, Any]]]]:
    """(path, N, recipients) for a re-derivable incumbent, else None.  path: 'actor' | 'sink'."""
    v = x.get("validation") or {}
    st, raw = v.get("status"), x.get("raw_profit")
    if st == "CONFIRMED":
        return "actor", v.get("confirmed_net_raw", v.get("cycle_token_net")), []
    if st == "MAGNITUDE_MISMATCH":
        if v.get("net_over_raw") is None or not raw:
            return None
        recips = v.get("profit_recipients") or []
        path = "sink" if str(v.get("reason", "")).startswith("SINK") else "actor"
        return path, int(round(v["net_over_raw"] * raw)), recips
    if st in ("CONFIRMED_SINK", "CONFIRMED_SINK_CONTRACT") or (st == "UNCONFIRMED" and v.get("sink_provisional")):
        recips = v.get("profit_recipients") or []
        if not recips:
            return None
        return "sink", sum(r["amount"] for r in recips), recips
    return None


def _dust_raw(cycle: str, dust_usd: float, decimals: Dict[str, int], prices: Dict[str, float]) -> float:
    d, p = decimals.get(cycle.lower()), prices.get(cycle.lower())
    return (dust_usd / p) * (10 ** d) if (d is not None and p is not None and p > 0) else 0.0


def _evidence(cands: List[Dict[str, Any]], rule: str, min_repeats: int) -> Dict[str, int]:
    """tx_hash -> level (2 headline, 1 contract tier, 0 none) for sink candidates under `rule`."""
    by_from: Dict[str, Dict[str, set]] = defaultdict(lambda: defaultdict(set))
    by_to: Dict[str, Dict[str, set]] = defaultdict(lambda: defaultdict(set))
    to_txs: Dict[str, set] = defaultdict(set)
    for c in cands:
        to_ = (c["x"].get("invoker_to") or "").lower()
        to_txs[to_].add(c["x"]["tx_hash"])
        for r in c["recips"]:
            by_from[r["addr"]][(c["x"].get("invoker_from") or "").lower()].add(c["x"]["tx_hash"])
            by_to[r["addr"]][to_].add(c["x"]["tx_hash"])
    out = {}
    for c in cands:
        x = c["x"]
        frm, to_ = (x.get("invoker_from") or "").lower(), (x.get("invoker_to") or "").lower()
        tot = sum(r["amount"] for r in c["recips"]) or 1
        lv = []
        for r in c["recips"]:
            if r["amount"] < 0.10 * tot:
                continue
            f, t = len(by_from[r["addr"]].get(frm, ())), len(by_to[r["addr"]].get(to_, ()))
            if rule == "from_or_to":                                     # OLD rule (r3l): either repeats >= N, no tiers
                lv.append(2 if max(f, t) >= min_repeats else 0)
            else:                                                        # NEW rule (r3m): originator headline, contract tier
                excl = (t / len(to_txs[to_])) if to_txs.get(to_) else 0.0
                lv.append(2 if f >= min_repeats else (1 if (t >= min_repeats and excl >= CONTRACT_EXCLUSIVITY) else 0))
        out[x["tx_hash"]] = min(lv or [2])
    return out


def total_under(incs: List[Dict[str, Any]], rel: float, dust_usd: float, sink_rule: str, min_repeats: int,
                decimals: Dict[str, int], prices: Dict[str, float], include=None) -> Dict[str, Any]:
    """Headline total (CONFIRMED + CONFIRMED_SINK) of `incs` under one rule set.  `include(x)` filters the coverage."""
    status: Dict[str, str] = {}
    cands: List[Dict[str, Any]] = []
    nvals: Dict[str, Optional[int]] = {}
    for x in incs:
        if include is not None and not include(x):
            continue
        tx = x["tx_hash"]
        st0 = (x.get("validation") or {}).get("status") or "UNKNOWN"
        d = _n_of(x)
        if d is None:
            status[tx] = st0                                              # not re-derivable: unchanged
            continue
        path, N, recips = d
        raw = x.get("raw_profit") or 0
        tol = max(rel * raw, _dust_raw(x.get("cycle_token") or "", dust_usd, decimals, prices))
        nvals[tx] = N
        if N is None:
            status[tx] = st0
        elif path == "actor":
            status[tx] = "CONFIRMED" if abs(N - raw) <= tol else "MAGNITUDE_MISMATCH"
        elif N < raw - tol:
            status[tx] = "UNCONFIRMED"
        elif N - raw > tol:
            status[tx] = "MAGNITUDE_MISMATCH"
        else:
            status[tx] = "SINK_CANDIDATE"
            cands.append({"x": x, "recips": recips})
    lv = _evidence(cands, sink_rule, min_repeats)
    for c in cands:
        status[c["x"]["tx_hash"]] = {2: "CONFIRMED_SINK", 1: "CONFIRMED_SINK_CONTRACT", 0: "UNCONFIRMED"}[lv[c["x"]["tx_hash"]]]
    tot = {"count": 0, "value_usd": 0.0, "value_null": 0}
    contract = {"count": 0, "value_usd": 0.0, "txs": []}
    for x in incs:
        tx = x["tx_hash"]
        st = status.get(tx)
        if st not in CONFIRMED + ("CONFIRMED_SINK_CONTRACT",):
            continue
        g = x.get("gross_profit_usd")
        orig = (x.get("validation") or {}).get("status")
        N, raw = nvals.get(tx), x.get("raw_profit") or 0
        if g is not None and orig not in ("CONFIRMED", "CONFIRMED_SINK", "CONFIRMED_SINK_CONTRACT") and N is not None and raw:
            g = g * (N / raw)                    # decoded-raw based USD -> receipt-net based USD
        if st == "CONFIRMED_SINK_CONTRACT":
            contract["count"] += 1
            contract["value_usd"] += g or 0.0
            contract["txs"].append({"tx": tx, "value_usd": g})
            continue
        tot["count"] += 1
        if g is None:
            tot["value_null"] += 1
        else:
            tot["value_usd"] += g
    contract["txs"] = sorted(contract["txs"], key=lambda r: -(r["value_usd"] or 0.0))[:5]
    return {"total": tot, "contract_tier": contract, "status": status}


def build_reconciliation(attr: Optional[Dict[str, Any]], decimals: Optional[Dict[str, int]] = None,
                         prices: Optional[Dict[str, float]] = None, old_rel: float = 0.01, old_dust_usd: float = 1.0,
                         new_rel: float = 0.05, new_dust_usd: float = 0.01, min_repeats: int = 3,
                         baseline_sources: Tuple[str, ...] = ("watchlist", "registry", "universe")) -> Dict[str, Any]:
    if not attr or not attr.get("incumbents"):
        return {"available": False}
    incs = attr["incumbents"]
    decimals, prices = decimals or {}, prices or {}
    has_src = all("meta_sources" in x for x in incs)
    base = (lambda x: all(s in baseline_sources for s in (x.get("meta_sources") or []) if s)) if has_src else None
    s0 = total_under(incs, old_rel, old_dust_usd, "from_or_to", min_repeats, decimals, prices, base)
    sa = total_under(incs, old_rel, old_dust_usd, "from_only", min_repeats, decimals, prices, base)
    sb = total_under(incs, new_rel, new_dust_usd, "from_only", min_repeats, decimals, prices, base)
    sc = total_under(incs, new_rel, new_dust_usd, "from_only", min_repeats, decimals, prices, None)
    steps = [("old_total", s0), ("a_sink_rule_from_or_to_to_from_only", sa), ("b_magnitude_tolerance", sb),
             ("c_coverage_all_incumbents", sc)]
    wf, prev = [], None
    for name, s in steps:
        t = s["total"]
        row = {"step": name, "total_usd": t["value_usd"], "count": t["count"]}
        if prev is not None:
            row["delta_usd"] = t["value_usd"] - prev["value_usd"]
            row["delta_count"] = t["count"] - prev["count"]
        if name.startswith("a_"):
            row["moved_to_contract_tier_usd"] = s["contract_tier"]["value_usd"] - s0["contract_tier"]["value_usd"]
            row["moved_to_contract_tier_count"] = s["contract_tier"]["count"] - s0["contract_tier"]["count"]
        wf.append(row)
        prev = t
    # headline straight from the stored statuses (the "actual" new total) for the closure check
    direct = {"count": 0, "value_usd": 0.0}
    for x in incs:
        if (x.get("validation") or {}).get("status") in CONFIRMED and x.get("gross_profit_usd") is not None:
            direct["count"] += 1
            direct["value_usd"] += x["gross_profit_usd"]
    limits = ["仅重算由量级/同主体证据逻辑产生的状态（CONFIRMED、CONFIRMED_SINK、CONFIRMED_SINK_CONTRACT、MAGNITUDE_MISMATCH、"
              "因缺证据被降级的 sink 候选）；AMBIGUOUS、UNCONFIRMED(无净流入)、UNKNOWN*、UNWRAPPED_NATIVE 保持原状态。",
              "dust_raw 需环路币的价格与 decimals（未提供则 dust 地板为 0）。",
              "旧规则下从未被记录为 sink 候选的交易（量级下界不满足而无 profit_recipients）无法在旧规则下复原。",
              "旧规则参数默认 old_rel=%.2g、old_dust=$%g（可配置），新规则 new_rel=%.2g、new_dust=$%g。" % (old_rel, old_dust_usd, new_rel, new_dust_usd)]
    if not has_src:
        limits.append("incumbent 缺 meta_sources（旧版 attribution 输出）：步骤 c 的覆盖基线无法划分，已跳过（c 的 delta 为 0）。")
    final = sc
    return {"available": True, "rules": {"old": {"rel_tol": old_rel, "dust_usd": old_dust_usd, "sink": "from_or_to>=%d" % min_repeats},
                                         "new": {"rel_tol": new_rel, "dust_usd": new_dust_usd, "sink": "from>=%d (headline)" % min_repeats}},
            "baseline_meta_sources": list(baseline_sources), "coverage_step_available": has_src,
            "waterfall": wf, "old_total_usd": wf[0]["total_usd"], "new_total_usd": wf[-1]["total_usd"],
            "headline_from_stored_statuses": direct,
            "residual_vs_stored_usd": wf[-1]["total_usd"] - direct["value_usd"],
            "contract_tier": {"label": "车队合约档（CONFIRMED_SINK_CONTRACT，含最大单笔）", "count": final["contract_tier"]["count"],
                              "value_usd": final["contract_tier"]["value_usd"], "top_txs": final["contract_tier"]["txs"],
                              "additive_to_headline": False, "sentence": NOTE_NOT_ADDITIVE},
            "limitations": limits}


def render_md(r: Dict[str, Any]) -> List[str]:
    if not r.get("available"):
        return ["", "## 对账：头条已实现对手总额的规则变更瀑布", "无对手交易输出。"]
    L = ["", "## 对账：头条已实现对手总额的规则变更瀑布",
         f"- 旧规则总额 {r['old_total_usd']:.6g} USD → 新规则总额 {r['new_total_usd']:.6g} USD（与存储状态直算的差 {r['residual_vs_stored_usd']:.6g}）"]
    for w in r["waterfall"]:
        L.append(f"  - {w['step']}: 总额 {w['total_usd']:.6g}" + (f"，变化 {w['delta_usd']:+.6g}（笔数 {w['delta_count']:+d}）" if "delta_usd" in w else "")
                 + (f"，其中移入车队合约档 {w['moved_to_contract_tier_usd']:.6g}（{w['moved_to_contract_tier_count']} 笔）" if "moved_to_contract_tier_usd" in w else ""))
    c = r["contract_tier"]
    L.append(f"- {c['label']}: {c['count']} 笔 / {c['value_usd']:.6g} USD；additive_to_headline={c['additive_to_headline']}；{c['sentence']}；最大几笔 {c['top_txs']}")
    L.append("- 局限: " + " ".join(r["limitations"]))
    return L
