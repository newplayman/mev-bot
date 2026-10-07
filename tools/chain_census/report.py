#!/usr/bin/env python3
"""
tools/chain_census/report.py (r3): census report from engine record-all decisions.

Inputs: decisions.jsonl(.gz), gate_result.json, attribution output (optional), txmeta (optional, informational),
final_state.json.gz (optional, only for pool venue/factory lookup).
Outputs: census_report.json and census_report.md (Chinese).  Amounts are in-window sums only; they are
never extrapolated to 24 h.  Samples with n < 20 are DEGENERATE.  All conclusion sentences are assembled
from the computed numbers.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.chain_census import chainwide, reconcile  # noqa: E402
from tools.chain_census.attribution import (ALL_STATUSES, CONFIRMED_STATUSES, load_decimals, load_prices,  # noqa: E402
                                            load_txmeta)
from tools.chain_census.episodes import (  # noqa: E402
    LIVE_PATH_WINDOW_MISSING, WINDOW_CAUSES, build_episodes, build_topic_index, coverage_gaps, iter_decisions,
    build_block_times, build_episodes_anypos, load_episodes, load_exclude_pools, parse_float)

DEGENERATE_N = 20
SECONDS_PER_BLOCK_ESTIMATE = 0.1


def compute_linear_percentile(data: List[float], q: float) -> Optional[float]:
    """Linear interpolation percentile (numpy method='linear')."""
    if not data:
        return None
    s = sorted(data)
    n = len(s)
    if n == 1:
        return float(s[0])
    idx = (q / 100.0) * (n - 1)
    i = int(math.floor(idx))
    f = idx - i
    if i >= n - 1:
        return float(s[-1])
    return float(s[i] + f * (s[i + 1] - s[i]))


def sha256_file(path: Optional[Path]) -> Optional[str]:
    if not path or not Path(path).exists():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_degenerate(n: int) -> bool:
    return n < DEGENERATE_N


def episode_metrics(eps: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(eps)
    closed = [e["duration_blocks"] for e in eps if e["status"] == "CLOSED"]
    peaks = [e["peak_net_usd"] for e in eps if e.get("peak_net_usd") is not None]
    st = Counter(e["status"] for e in eps)
    d50, d90 = compute_linear_percentile(closed, 50), compute_linear_percentile(closed, 90)
    le1 = (sum(1 for d in closed if d <= 1) / len(closed)) if closed else None
    p50, p90 = compute_linear_percentile(peaks, 50), compute_linear_percentile(peaks, 90)
    total = sum(peaks)
    out = {
        "n_episodes": n, "degenerate": is_degenerate(len(closed)), "status_counts": dict(st),
        "right_censored_share": (st.get("RIGHT_CENSORED", 0) / n) if n else None,
        "n_closed": len(closed), "close_uncertain_episodes": sum(1 for e in eps if e.get("close_uncertain")), "duration_blocks_p50": d50, "duration_blocks_p90": d90,
        "closed_le1_block_ratio": le1,
        "peak_net_usd_p50": p50, "peak_net_usd_p90": p90, "peak_net_usd_sum": total,
    }
    tag = "DEGENERATE(n_closed<20) " if out["degenerate"] else ""
    cs = out["right_censored_share"]
    le1_s = f"{le1:.1%}" if le1 is not None else "n/a"
    out["conclusion"] = (
        f"{tag}共 {n} 个 episode（已关闭 {len(closed)}，右删失 {st.get('RIGHT_CENSORED', 0)}（占比 {('%.1f%%' % (cs * 100)) if cs is not None else 'n/a'}，持续时长统计排除右删失故偏短），"
        f"关闭未知 {st.get('UNKNOWN_CLOSE', 0)}；含无法判定块的 close_uncertain {out['close_uncertain_episodes']}）；持续块数 p50={_f(d50)} p90={_f(d90)}，"
        f"<=1 块关闭占比 {le1_s}；峰值净利 p50={_f(p50)} USD，p90={_f(p90)} USD，窗口内合计 {total:.6g} USD（理论峰值之和，未外推）。"
    )
    return out


def _f(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{x:.6g}"


def _signal_level(gs: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for g in sorted(gs):
        r = dict(gs[g])
        n = r["blocked_signals"]
        r["unpriced_share"] = (r["unpriced_signals"] / n) if n else None
        out[g] = r
    return out


def window_attribution_table(counts: Dict[str, int]) -> Dict[str, Any]:
    rows = {}
    for c in WINDOW_CAUSES:
        rows[c] = {"count": counts.get(c, 0), "label": "真池失效" if c == "BOOTSTRAP_FAILED" else "普查口径伪影"}
    rows[LIVE_PATH_WINDOW_MISSING] = {"count": counts.get(LIVE_PATH_WINDOW_MISSING, 0), "label": "现网路径 window_missing（无 ra_window_cause）"}
    return {"rows": rows, "other_not_ok": counts.get("OTHER_NOT_OK", 0)}


def load_whitelist(path: Optional[Path]) -> Optional[set]:
    """Live pool whitelist -> set of lowercase pool keys.  Accepts a list (of strings or of dicts with
    pool/address/pool_id), a dict containing lists (all string items unioned), or a plain dict (keys)."""
    if not path:
        return None
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)

    def items(lst):
        for x in lst:
            if isinstance(x, str):
                yield x
            elif isinstance(x, dict):
                for k in ("pool", "address", "pool_id", "id"):
                    if isinstance(x.get(k), str):
                        yield x[k]
                        break
    out: set = set()
    if isinstance(d, list):
        out |= set(i.lower() for i in items(d))
    elif isinstance(d, dict):
        lists = [v for v in d.values() if isinstance(v, list)]
        if lists:
            for v in lists:
                out |= set(i.lower() for i in items(v))
        else:
            out |= {k.lower() for k in d if isinstance(k, str) and k.lower().startswith("0x")}
    return {x for x in out if x.startswith("0x")}


def load_watchlist_volumes(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    """Census watchlist {"pools": {key: {"usd_volume": float}}, "_meta": {...}} -> {"volumes": {key: float|None}, "source": ...}."""
    if not path:
        return None
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)
    vols: Dict[str, Optional[float]] = {}
    for k, v in (d.get("pools") or {}).items():
        u = v.get("usd_volume") if isinstance(v, dict) else None
        vols[k.lower()] = float(u) if isinstance(u, (int, float)) and not isinstance(u, bool) else None
    meta = d.get("_meta") if isinstance(d.get("_meta"), dict) else {}
    snap = next((meta[k] for k in ("liquidity_snapshot_date", "liquidity_state_date", "snapshot_date", "liquidity_state_file", "liquidity_state_mtime") if k in meta), None)
    return {"volumes": vols, "path": str(path), "liquidity_snapshot": snap}


def annotate_volume(eps: List[Dict[str, Any]], wl: Optional[Dict[str, Any]], threshold: float) -> None:
    """low_pool_volume: either pool's usd_volume < threshold; missing usd_volume (or pool absent) counts as below
    and is tallied via usd_volume_missing.  Pool-level, so the row goes into both peak-set and union sets."""
    for e in eps:
        if wl is None:
            e["low_pool_volume"], e["usd_volume_missing"] = None, None
            continue
        vs = [wl["volumes"].get(e["pool_cheap"]), wl["volumes"].get(e["pool_expensive"])]
        e["usd_volume_missing"] = any(v is None for v in vs)
        e["low_pool_volume"] = any(v is None or v < threshold for v in vs)
        if e["low_pool_volume"]:
            ps = e.get("peak_signal")
            if ps is not None:
                ps["would_block"] = list(ps.get("would_block") or [])
                if "LOW_POOL_VOLUME" not in ps["would_block"]:
                    ps["would_block"].append("LOW_POOL_VOLUME")
            e["would_block_union"] = sorted(set(e.get("would_block_union") or []) | {"LOW_POOL_VOLUME"})


def annotate_episodes(eps: List[Dict[str, Any]], whitelist: Optional[set]) -> None:
    """Adds both_in_whitelist and the independent funnel rows NOT_IN_WHITELIST / TAX_UNKNOWN
    (to the peak-signal blocking set and the union set)."""
    for e in eps:
        wb = e.setdefault("peak_signal", {}) or {}
        add = []
        if whitelist is not None:
            e["both_in_whitelist"] = (e["pool_cheap"] in whitelist) and (e["pool_expensive"] in whitelist)
            if not e["both_in_whitelist"]:
                add.append("NOT_IN_WHITELIST")
        else:
            e["both_in_whitelist"] = None
        est = wb.get("estimate") or {}
        e["tax_known"] = est.get("tax_status") == "KNOWN"
        if not e["tax_known"] and e.get("peak_signal"):
            add.append("TAX_UNKNOWN")
        if add and e.get("peak_signal") is not None:
            e["peak_signal"]["would_block"] = list(e["peak_signal"].get("would_block") or []) + [a for a in add if a not in (e["peak_signal"].get("would_block") or [])]
            e["would_block_union"] = sorted(set(e.get("would_block_union") or []) | set(add))


def tick_to_word(tick: int, spacing: int) -> int:
    """compressed = floor(tick / spacing) (floor, not truncation, for negatives); word = compressed >> 8."""
    return (tick // spacing) >> 8


def span_consistent(sp: Dict[str, Any]) -> bool:
    """word_start/word_end must equal the words derived from tick_start/tick_end and tick_spacing."""
    ts, te, sc = sp.get("tick_start"), sp.get("tick_end"), sp.get("tick_spacing")
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in (ts, te, sc)) or sc <= 0:
        return False
    return tick_to_word(ts, sc) == sp.get("word_start") and tick_to_word(te, sc) == sp.get("word_end")


def tick_span_status(ep: Dict[str, Any], gate: Optional[Dict[str, Any]],
                     venues: Dict[str, Tuple[str, str]]) -> Tuple[Optional[str], List[int]]:
    """Checks the peak signal's V3/V4 legs against the gate's verified bitmap words.
    Returns (flag, words_crossed per leg).  flag: None | TICK_SPAN_UNKNOWN | TICKS_BEYOND_SAMPLE.
    A pool whose venue is unknown is treated as possibly V3/V4 (fail-closed)."""
    est = (ep.get("peak_signal") or {}).get("estimate") or {}
    spans = est.get("leg_tick_spans") if isinstance(est, dict) else None
    spans = spans if isinstance(spans, list) else []
    verified = (gate or {}).get("verified_bitmap_words") or {}
    flag = None
    crossed: List[int] = []
    for pool in (ep["pool_cheap"], ep["pool_expensive"]):
        venue = (venues.get(pool) or (None, None))[0]
        if venue == "v2":
            continue
        legs = [sp for sp in spans if isinstance(sp, dict) and str(sp.get("pool", "")).lower() == pool]
        words: set = set()
        ok = bool(legs)
        for sp in legs:
            a, b = sp.get("word_start"), sp.get("word_end")
            if not isinstance(a, int) or not isinstance(b, int) or isinstance(a, bool) or isinstance(b, bool) \
                    or not span_consistent(sp):
                ok = False
                break
            words |= set(range(min(a, b), max(a, b) + 1))
        if not ok:
            return "TICK_SPAN_UNKNOWN", crossed
        crossed.append(len(words))
        if not words <= set(verified.get(pool, [])):
            flag = flag or "TICKS_BEYOND_SAMPLE"
    return flag, crossed


def annotate_tick_spans(eps: List[Dict[str, Any]], gate: Optional[Dict[str, Any]],
                        venues: Dict[str, Tuple[str, str]]) -> None:
    for e in eps:
        e["tick_flag"], e["legs_words_crossed"] = tick_span_status(e, gate, venues)


def tick_span_section(checked: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(checked)
    beyond = [e for e in checked if e["tick_flag"] == "TICKS_BEYOND_SAMPLE"]
    unk = [e for e in checked if e["tick_flag"] == "TICK_SPAN_UNKNOWN"]
    legs = [c for e in checked for c in e["legs_words_crossed"]]
    psum = lambda l: sum(e.get("peak_net_usd") or 0.0 for e in l)
    return {
        "episodes_checked": n,
        "ticks_beyond_sample": {"count": len(beyond), "share": (len(beyond) / n) if n else None, "peak_net_usd_sum": psum(beyond)},
        "tick_span_unknown": {"count": len(unk), "share": (len(unk) / n) if n else None, "peak_net_usd_sum": psum(unk)},
        "words_crossed_legs": {"n_legs": len(legs), "p50": compute_linear_percentile(legs, 50),
                               "p90": compute_linear_percentile(legs, 90), "max": max(legs) if legs else None},
        "note": "TICKS_BEYOND_SAMPLE / TICK_SPAN_UNKNOWN 视为未验证，不计入已验证总判。",
    }


def unknown_pool_breakdown(pools: Dict[str, int], no_pool_field: int, registry_path: Optional[Path]) -> Dict[str, Any]:
    """Classifies skip_reason=unknown_pool logs by the registry (loaded with the production
    tools.shadow.pool_watchlist.load_json; registry = {"pools": {key: meta}})."""
    out: Dict[str, Any] = {"lines_without_pool_field": no_pool_field, "registry_given": bool(registry_path)}
    if not registry_path:
        out["classes"] = {}
        return out
    from tools.shadow.pool_watchlist import load_json
    reg = {k.lower(): v for k, v in (load_json(Path(registry_path)).get("pools") or {}).items()}
    cls: Dict[str, Dict[str, Any]] = {}
    fac: Dict[str, Dict[str, Any]] = {}

    def bump(table, key, pool, n):
        r = table.setdefault(key, {"logs": 0, "pools": set()})
        r["logs"] += n
        r["pools"].add(pool)

    for pool, n in pools.items():
        meta = reg.get(pool)
        if meta is None:
            bump(cls, "NOT_IN_REGISTRY", pool, n)
            continue
        status = str(meta.get("status"))
        venue = str(meta.get("venue"))
        bump(cls, f"IN_REGISTRY:{venue}:{status}", pool, n)
        bump(fac, str(meta.get("factory") or f"venue={venue}"), pool, n)
    fin = lambda t: {k: {"logs": v["logs"], "distinct_pools": len(v["pools"])} for k, v in t.items()}
    top = sorted(fin(fac).items(), key=lambda kv: (-kv[1]["logs"], kv[0]))[:20]
    out["classes"] = dict(sorted(fin(cls).items()))
    out["top20_registry_factories"] = [{"factory": k, **v} for k, v in top]
    return out


def engine_flags(metrics_path: Optional[Path]) -> Dict[str, Any]:
    """census_eager_hooked provenance from the engine metrics.json `args` (True/False/'unknown')."""
    note = "eager-hooked 打开时，hooked 池窗口与现网不一一对应，只用于排序"
    val: Any = "unknown"
    if metrics_path and Path(metrics_path).exists():
        try:
            with open(metrics_path, "r", encoding="utf-8") as f:
                args = json.load(f).get("args")
        except (OSError, ValueError):
            args = None
        if isinstance(args, dict):
            keys = {str(k).replace("_", "-").lstrip("-") for k, v in args.items() if v not in (False, None)}
            val = "census-eager-hooked" in keys
        elif isinstance(args, list):
            val = any(str(a).split("=")[0] == "--census-eager-hooked" for a in args)
        elif isinstance(args, str):
            val = "--census-eager-hooked" in args.split()
    return {"census_eager_hooked": val, "note": note}


_GATE_ZERO = {"blocked_episodes": 0, "blocked_positive_episodes": 0, "blocked_positive_net_usd": 0.0,
              "only_this_gate_episodes": 0, "only_this_gate_net_usd": 0.0,
              "union_blocked_episodes": 0, "union_blocked_positive_episodes": 0, "union_blocked_positive_net_usd": 0.0}


def funnel(eps: List[Dict[str, Any]], gate_signals: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Independent marginal funnel: an episode blocked by two gates counts under both (non-additive)."""
    gates: Dict[str, Dict[str, float]] = {}
    for e in eps:
        wb = set((e.get("peak_signal") or {}).get("would_block") or [])
        net = e.get("peak_net_usd") or 0.0
        for g in set(e.get("would_block_union") or []):
            u = gates.setdefault(g, dict(_GATE_ZERO))
            u["union_blocked_episodes"] += 1
            if net > 0:
                u["union_blocked_positive_episodes"] += 1
                u["union_blocked_positive_net_usd"] += net
        for g in wb:
            r = gates.setdefault(g, dict(_GATE_ZERO))
            r["blocked_episodes"] += 1
            if net > 0:
                r["blocked_positive_episodes"] += 1
                r["blocked_positive_net_usd"] += net
            if wb == {g}:
                r["only_this_gate_episodes"] += 1
                r["only_this_gate_net_usd"] += net
    order = [e for e in eps if e.get("would_order")]
    capped = [e for e in eps if e.get("record_all_capped")]
    no_block = [e for e in eps if not ((e.get("peak_signal") or {}).get("would_block"))]
    return {
        "note": "各门控为独立边际计数（非累加）；blocked_* 取峰值净利所在信号的 would_block；union_* 取该 episode 全程所有正利润信号 would_block 的并集；only_this_gate 指峰值信号 would_block 恰好只有该门控。",
        "gates": {g: gates[g] for g in sorted(gates)},
        "would_order_episodes": len(order),
        "would_order_net_usd": sum(e.get("peak_net_usd") or 0.0 for e in order),
        "signal_level": _signal_level(gate_signals or {}),
        "record_all_capped_episodes": len(capped),
        "no_blocking_gate_episodes": len(no_block),
    }


def venue_info_from_final_state(path: Optional[Path]) -> Dict[str, Tuple[str, str]]:
    if not path or not Path(path).exists():
        return {}
    op = gzip.open if str(path).endswith(".gz") else open
    with op(path, "rt", encoding="utf-8") as f:
        fs = json.load(f)
    return {k.lower(): (v.get("venue") or "?", (v.get("factory") or "none").lower())
            for k, v in (fs.get("pools") or {}).items()}


def load_pool_verdicts(path: Optional[Path]) -> Optional[Dict[str, str]]:
    if not path or not Path(path).exists():
        return None
    out: Dict[str, str] = {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                out[r["pool"].lower()] = r["verdict"]
    return out


def gate_exclusion_reason(ep: Dict[str, Any], gate: Optional[Dict[str, Any]],
                          verdicts: Optional[Dict[str, str]]) -> Optional[str]:
    """None when BOTH leg pools are VERIFIED by the gate; otherwise the reason (first failing pool).
    Fail-closed: no gate / GATE_NOT_RUN / REFUSED / no per-pool verdicts / pool missing from gate -> excluded.
    Venue/factory rates are only a health indicator and play no role here."""
    if not gate or gate.get("status") in ("GATE_NOT_RUN", "REFUSED"):
        return "GATE_NOT_RUN"
    if verdicts is None:
        return "NO_POOL_VERDICTS"
    for pool in (ep["pool_cheap"], ep["pool_expensive"]):
        v = verdicts.get(pool)
        if v is None:
            return "NOT_IN_GATE"
        if v != "VERIFIED":
            return v
    return None


def _combo(ep: Dict[str, Any], venues: Dict[str, Tuple[str, str]]) -> str:
    a = venues.get(ep["pool_cheap"], ("?", ""))[0]
    b = venues.get(ep["pool_expensive"], ("?", ""))[0]
    return f"{a}->{b}"


def attribution_section(eps: List[Dict[str, Any]], attr: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if attr is None:
        return {"available": False}
    by_id = {e.get("episode_id"): e for e in attr.get("episodes", [])}
    id_mismatch = sum(1 for e in eps if e.get("episode_id") not in by_id)
    taken = [by_id[e["episode_id"]] for e in eps if by_id.get(e["episode_id"], {}).get("taken_by_incumbent")]
    lags = [t["lag_blocks"] for t in taken if t.get("lag_blocks") is not None]
    idxs = [t["tx_index"] for t in taken if t.get("tx_index") is not None]
    to_cnt = Counter(t.get("incumbent_to") for t in taken)
    def _usd(t):
        gp = t.get("incumbent_gross_profit")
        return gp.get("usd") if gp else None
    conf = [t for t in taken if t.get("incumbent_validation") in CONFIRMED_STATUSES]
    profit_usd = sum(_usd(t) for t in conf if _usd(t) is not None)           # headline: receipt-CONFIRMED only
    null_usd = sum(1 for t in conf if _usd(t) is None)
    by_val = {}
    for st in ALL_STATUSES:
        grp = [t for t in taken if (t.get("incumbent_validation") or "UNKNOWN") == st]
        by_val[st] = {"count": len(grp), "gross_usd_sum": sum(_usd(t) for t in grp if _usd(t) is not None)}
    raw_by_token: Dict[str, int] = defaultdict(int)
    for t in taken:
        gp = t.get("incumbent_gross_profit")
        if gp:
            raw_by_token[gp["token"]] += gp["raw_amount"]
    lag1 = (sum(1 for x in lags if x == 1) / len(lags)) if lags else None
    out = {
        "available": True, "n_episodes": len(eps), "taken_episodes": len(taken), "degenerate": is_degenerate(len(taken)),
        "lag_blocks_p50": compute_linear_percentile(lags, 50), "lag_blocks_p90": compute_linear_percentile(lags, 90),
        "lag1_ratio": lag1, "tx_index_distribution": dict(sorted(Counter(idxs).items())),
        "tx_index_p50": compute_linear_percentile(idxs, 50),
        "incumbent_validation_taken": by_val,
        "incumbent_gross_profit_usd_sum": profit_usd, "incumbent_gross_profit_usd_null_count": null_usd,
        "incumbent_gross_profit_raw_by_token": dict(raw_by_token),
        "top10_incumbent_to": [{"to": k, "count": v} for k, v in to_cnt.most_common(10)],
        "flags": list((attr.get("summary") or {}).get("flags") or []) + (["EPISODE_ID_MISMATCH"] if id_mismatch else []),
        "episode_id_mismatch": id_mismatch,
        "coverage": (attr.get("summary") or {}).get("coverage"),
        "hooked": (attr.get("summary") or {}).get("hooked"),
        "same_block_later_tx_episodes": sum(1 for t in (by_id[e["episode_id"]] for e in eps if e.get("episode_id") in by_id)
                                            if (t.get("same_block_later_tx") or 0) > 0),
        "direction_unverified_matches": sum(1 for t in taken if t.get("direction_verified") is False),
    }
    tag = "DEGENERATE(n<20) " if out["degenerate"] else ""
    out["conclusion"] = (
        f"{tag}{len(eps)} 个 episode 中 {len(taken)} 个被对手吃掉；lag 块数 p50={_f(out['lag_blocks_p50'])} "
        f"p90={_f(out['lag_blocks_p90'])}，lag=1 占比 {('%.1f%%' % (lag1 * 100)) if lag1 is not None else 'n/a'}；"
        f"对手毛利(仅回执净流 CONFIRMED+CONFIRMED_SINK，{len(conf)} 笔) USD 合计 {profit_usd:.6g}（另 {null_usd} 笔因缺 decimals/价格为 null；"
        f"CONFIRMED_SINK_CONTRACT {by_val['CONFIRMED_SINK_CONTRACT']['count']}（次要，不计入）、UNWRAPPED_NATIVE {by_val['UNWRAPPED_NATIVE']['count']}、AMBIGUOUS {by_val['AMBIGUOUS']['count']}、UNCONFIRMED {by_val['UNCONFIRMED']['count']}、UNKNOWN_NATIVE {by_val['UNKNOWN_NATIVE']['count']}、"
        f"UNKNOWN {by_val['UNKNOWN']['count']} 笔不计入）。"
    )
    return out



def _uf_groups(n: int, edges) -> List[List[int]]:
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
    groups: Dict[int, List[int]] = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)
    return list(groups.values())


def build_clusters(eps: List[Dict[str, Any]], window_end: Optional[int]) -> List[Dict[str, Any]]:
    """Union-find over episodes that share a pool AND whose [open_block, close_block) intervals overlap
    (still-open episodes extend to window_end+1).  A dislocated pool is priced ONCE: cluster value = MAX peak over its
    episodes (never the sum)."""
    def iv(e):
        end = e["close_block"] if e.get("close_block") is not None else ((window_end + 1) if window_end is not None else e["open_block"] + 1)
        return e["open_block"], end
    edges = []
    for i in range(len(eps)):
        ai, bi = iv(eps[i])
        for j in range(i + 1, len(eps)):
            if {eps[i]["pool_cheap"], eps[i]["pool_expensive"]} & {eps[j]["pool_cheap"], eps[j]["pool_expensive"]}:
                aj, bj = iv(eps[j])
                if ai < bj and aj < bi:
                    edges.append((i, j))
    out = []
    for g in _uf_groups(len(eps), edges):
        es = [eps[i] for i in g]
        closed = all(e.get("close_block") is not None for e in es)
        o = min(e["open_block"] for e in es)
        c = max(e["close_block"] for e in es) if closed else None
        out.append({"n_pairs": len(es), "value_usd": max((e.get("peak_net_usd") or 0.0) for e in es),
                    "sum_of_pairs_usd": sum((e.get("peak_net_usd") or 0.0) for e in es),
                    "open_block": o, "close_block": c, "duration_blocks": (c - o) if closed else None,
                    "status": "CLOSED" if closed else "RIGHT_CENSORED",
                    "episode_ids": [e["episode_id"] for e in es],
                    "would_order_any": any(e.get("would_order") for e in es),
                    "would_order_all": all(e.get("would_order") for e in es),
                    "_eps": es})
    return out


def _ex_top(vals: List[float], k: int) -> Dict[str, Any]:
    rest = sorted(vals, reverse=True)[k:]
    return {"removed": min(k, len(vals)), "count": len(rest), "value_sum": sum(rest),
            "value_p50": compute_linear_percentile(rest, 50), "value_p90": compute_linear_percentile(rest, 90)}


def cluster_attribution(clusters: List[Dict[str, Any]], attr: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Cluster level: a cluster is eaten if >=1 of its episodes was matched; its lag is the MIN lag of its eaten episodes."""
    if not attr:
        return {"available": False}
    by_id = {e.get("episode_id"): e for e in attr.get("episodes", [])}
    lags = []
    eaten = 0
    for c in clusters:
        ls = [by_id[i]["lag_blocks"] for i in c["episode_ids"]
              if by_id.get(i, {}).get("taken_by_incumbent") and by_id[i].get("lag_blocks") is not None]
        if ls:
            eaten += 1
            lags.append(min(ls))
    n = len(clusters)
    dist = dict(sorted(Counter(lags).items()))
    return {"available": True, "clusters_total": n, "clusters_eaten": eaten, "eaten_ratio": (eaten / n) if n else None,
            "lag_p50": compute_linear_percentile(lags, 50), "lag_p90": compute_linear_percentile(lags, 90),
            "lag1_ratio": (sum(1 for x in lags if x == 1) / len(lags)) if lags else None, "lag_distribution": dist,
            "degenerate": is_degenerate(eaten)}


def cluster_section(clusters: List[Dict[str, Any]], pair_eps: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(clusters)
    closed = [c["duration_blocks"] for c in clusters if c["status"] == "CLOSED"]
    vals = [c["value_usd"] for c in clusters]
    gates: Dict[str, Dict[str, Any]] = {}
    for c in clusters:
        sets = [set((e.get("peak_signal") or {}).get("would_block") or []) for e in c["_eps"]]
        for g in set().union(*sets) if sets else set():
            r = gates.setdefault(g, {"all_blocked_clusters": 0, "all_blocked_value_usd": 0.0,
                                     "any_blocked_clusters": 0, "any_blocked_value_usd": 0.0})
            r["any_blocked_clusters"] += 1
            r["any_blocked_value_usd"] += c["value_usd"]
            if all(g in x for x in sets):
                r["all_blocked_clusters"] += 1
                r["all_blocked_value_usd"] += c["value_usd"]
    deg = is_degenerate(len(closed))
    le1 = (sum(1 for d in closed if d <= 1) / len(closed)) if closed else None
    pair_sum = sum((e.get("peak_net_usd") or 0.0) for e in pair_eps)
    out = {
        "n_clusters": n, "degenerate": deg, "n_closed": len(closed),
        "value_p50": compute_linear_percentile(vals, 50), "value_p90": compute_linear_percentile(vals, 90),
        "value_sum": sum(vals),
        "duration_p50": compute_linear_percentile(closed, 50), "duration_p90": compute_linear_percentile(closed, 90),
        "closed_le1_block_ratio": le1,
        "right_censored_share": (sum(1 for c in clusters if c["status"] == "RIGHT_CENSORED") / n) if n else None,
        "pre_dedup_pair_level": {"episodes": len(pair_eps), "peak_sum_usd": pair_sum,
                                 "note": "pair-level, non-independent: one dislocated pool counted once per counterpart"},
        "post_dedup_cluster_level": {"clusters": n, "value_sum_usd": sum(vals),
                                     "note": "cluster value = max over counterparts (liquidity-split allocation NOT implemented)"},
        "would_order_any": sum(1 for c in clusters if c["would_order_any"]),
        "would_order_all": sum(1 for c in clusters if c["would_order_all"]),
        "would_order_value_any_usd": sum(c["value_usd"] for c in clusters if c["would_order_any"]),
        "funnel": {g: gates[g] for g in sorted(gates)},
        "ex_top5": _ex_top(vals, 5),
        "top_pairs_share_note": "per-pair top-10 share is a pair-level figure",
    }
    tag = "DEGENERATE(n_closed<20) " if deg else ""
    le1_s = f"{le1:.1%}" if le1 is not None else "n/a"
    out["conclusion"] = (f"{tag}共 {n} 个机会簇（块末仍开；pair 级 {len(pair_eps)} 个，峰值之和 {pair_sum:.6g} USD 非独立）；"
                         f"簇价值 p50={_f(out['value_p50'])} p90={_f(out['value_p90'])} 合计 {out['value_sum']:.6g} USD（取簇内最大，未外推）；"
                         f"持续块数 p50={_f(out['duration_p50'])} p90={_f(out['duration_p90'])}，<=1 块关闭占比 {le1_s}（已关闭 {len(closed)} 个）。")
    return out


def intra_block_section(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """块内抹平: positive inside a block but NOT open at block end.  Excluded from capturable value.
    Pre-dedup = pair records; post-dedup = clusters of records sharing a pool within the same block (value = max)."""
    n = len(records)
    edges = []
    for i in range(n):
        for j in range(i + 1, n):
            if records[i]["block"] == records[j]["block"] and \
                    {records[i]["pool_cheap"], records[i]["pool_expensive"]} & {records[j]["pool_cheap"], records[j]["pool_expensive"]}:
                edges.append((i, j))
    groups = _uf_groups(n, edges)
    same = sum(1 for r in records if r["same_tx"] is True)
    later = sum(1 for r in records if r["same_tx"] is False)
    unk = sum(1 for r in records if r["same_tx"] is None)
    gaps_l = [r["log_gap"] for r in records if r["log_gap"] is not None]
    gaps_t = [r["tx_gap"] for r in records if r["tx_gap"] is not None]
    cl_vals = [max(records[i]["peak_net_usd"] for i in g) for g in groups]
    cl_same = sum(1 for g in groups if all(records[i]["same_tx"] is True for i in g))
    return {
        "pre_dedup": {"count": n, "peak_sum_usd": sum(r["peak_net_usd"] for r in records)},
        "post_dedup": {"clusters": len(groups), "value_sum_usd": sum(cl_vals),
                       "clusters_all_same_tx": cl_same,
                       "note": "one (pool, block) cluster counted once, value = max counterpart"},
        "closed_by_same_tx": same, "closed_by_later_tx": later, "tx_unknown": unk,
        "log_gap_p50": compute_linear_percentile(gaps_l, 50), "tx_gap_p50": compute_linear_percentile(gaps_t, 50),
        "excluded_from_capturable_value": True,
    }



def _block_times(cov: Dict[str, Any], shards_dir: Optional[Path]) -> Tuple[Dict[int, float], Optional[str]]:
    """block -> seconds.  Prefer shard `blockTimestamp`; else the decisions' recv_ns (first line of the block)."""
    if shards_dir:
        t = build_block_times(Path(shards_dir))
        if t:
            return {b: float(x) for b, x in t.items()}, "shards.blockTimestamp"
    if cov.get("block_recv_ns"):
        return {b: ns / 1e9 for b, ns in cov["block_recv_ns"].items()}, "decisions.recv_ns"
    return {}, None


def build_time_series(clusters, intra_records, included, attr, block_times, bucket_seconds, source) -> Dict[str, Any]:
    """Per-bucket (default hourly) series: cluster count/value, intra-block value (dedup per (pool,block) group),
    incumbent-eaten episodes.  EVERY bucket from the first to the last is emitted (empty ones are zeros).  The trailing
    bucket is PARTIAL when the observed time inside it is shorter than bucket_seconds: it is reported separately with its
    actual seconds and excluded from the median / worst / best statistics."""
    import bisect
    if not block_times:
        return {"available": False}
    known = sorted(block_times)
    t0 = min(block_times.values())
    t_last = max(block_times.values())

    def bucket(b: int) -> Optional[int]:
        t = block_times.get(b)
        if t is None:
            i = bisect.bisect_right(known, b) - 1
            if i < 0:
                return None
            t = block_times[known[i]]
        return int((t - t0) // bucket_seconds)

    last_k = int((t_last - t0) // bucket_seconds)
    series: Dict[int, Dict[str, Any]] = {
        k: {"bucket": k, "clusters": 0, "cluster_value_usd": 0.0, "intra_block_value_usd": 0.0,
            "intra_block_clusters": 0, "eaten_episodes": 0, "partial": False} for k in range(last_k + 1)}
    for c in clusters:
        k = bucket(c["open_block"])
        if k is not None and k in series:
            series[k]["clusters"] += 1
            series[k]["cluster_value_usd"] += c["value_usd"]
    n = len(intra_records)
    edges = [(i, j) for i in range(n) for j in range(i + 1, n)
             if intra_records[i]["block"] == intra_records[j]["block"]
             and {intra_records[i]["pool_cheap"], intra_records[i]["pool_expensive"]}
             & {intra_records[j]["pool_cheap"], intra_records[j]["pool_expensive"]}]
    for g in _uf_groups(n, edges):
        k = bucket(intra_records[g[0]]["block"])
        if k is not None and k in series:
            series[k]["intra_block_clusters"] += 1
            series[k]["intra_block_value_usd"] += max(intra_records[i]["peak_net_usd"] for i in g)
    if attr:
        by_id = {e.get("episode_id"): e for e in attr.get("episodes", [])}
        for e in included:
            if by_id.get(e["episode_id"], {}).get("taken_by_incumbent"):
                k = bucket(e["open_block"])
                if k is not None and k in series:
                    series[k]["eaten_episodes"] += 1
    span_last = t_last - (t0 + last_k * bucket_seconds)
    partial = None
    if span_last < bucket_seconds:
        series[last_k]["partial"] = True
        series[last_k]["seconds"] = span_last
        partial = series[last_k]
    rows = [series[k] for k in sorted(series)]
    full = [r for r in rows if not r["partial"]]
    vals = sorted(full, key=lambda r: r["cluster_value_usd"])
    return {"available": True, "bucket_seconds": bucket_seconds, "time_source": source, "buckets": rows,
            "n_buckets": len(rows), "n_full_buckets": len(full), "partial_bucket": partial,
            "median_bucket": vals[(len(vals) - 1) // 2] if vals else None, "worst_bucket": vals[0] if vals else None,
            "best_bucket": vals[-1] if vals else None}


def cluster_actual_vs_theoretical(clusters: List[Dict[str, Any]], attr: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Per cluster: sum of the CONFIRMED actual gross (USD) of the incumbents matched to its episodes vs the cluster value
    (max peak).  Clusters without a confirmed incumbent are listed separately."""
    if not attr:
        return {"available": False}
    by_id = {e.get("episode_id"): e for e in attr.get("episodes", [])}
    rows, none = [], []
    for c in clusters:
        act, n_conf, seen = 0.0, 0, set()
        for i in c["episode_ids"]:
            a = by_id.get(i, {})
            tx = a.get("incumbent_tx_hash")
            if a.get("taken_by_incumbent") and a.get("incumbent_validation") in CONFIRMED_STATUSES and tx not in seen:
                seen.add(tx)
                n_conf += 1
                u = (a.get("incumbent_gross_profit") or {}).get("usd")
                if u is not None:
                    act += u
        row = {"open_block": c["open_block"], "cluster_value_usd": c["value_usd"], "actual_confirmed_usd": act,
               "confirmed_incumbents": n_conf}
        (rows if n_conf else none).append(row)
    th = [r["cluster_value_usd"] for r in rows]
    ac = [r["actual_confirmed_usd"] for r in rows]
    return {"available": True, "clusters_with_confirmed_incumbent": len(rows),
            "theoretical_sum": sum(th), "theoretical_median": compute_linear_percentile(th, 50),
            "actual_sum": sum(ac), "actual_median": compute_linear_percentile(ac, 50), "rows": rows[:200],
            "clusters_without_confirmed_incumbent": {"count": len(none), "theoretical_sum": sum(r["cluster_value_usd"] for r in none),
                                                     "rows": none[:200]}}


def actual_vs_theoretical(eps: List[Dict[str, Any]], attr: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Matched episodes: incumbent ACTUAL gross (USD, receipt-CONFIRMED only for the headline totals) next to our
    THEORETICAL peak.  The unvalidated totals are shown separately, labelled."""
    if not attr:
        return {"available": False}
    by_id = {e.get("episode_id"): e for e in attr.get("episodes", [])}
    rows = []
    for e in eps:
        a = by_id.get(e["episode_id"])
        if a and a.get("taken_by_incumbent"):
            gp = a.get("incumbent_gross_profit") or {}
            rows.append({"episode_id": e["episode_id"], "theoretical_usd": e.get("peak_net_usd"), "actual_usd": gp.get("usd"),
                         "validation": a.get("incumbent_validation") or "UNKNOWN"})

    def tot(rs):
        th = [r["theoretical_usd"] for r in rs if r["theoretical_usd"] is not None]
        ac = [r["actual_usd"] for r in rs if r["actual_usd"] is not None]
        return {"matched": len(rs), "theoretical_sum": sum(th), "theoretical_median": compute_linear_percentile(th, 50),
                "actual_n": len(ac), "actual_sum": sum(ac), "actual_median": compute_linear_percentile(ac, 50)}
    conf = [r for r in rows if r["validation"] in CONFIRMED_STATUSES]
    return {"available": True, "rows": rows[:200], "confirmed_only": tot(conf),
            "all_matched_unvalidated": dict(tot(rows), label="含 AMBIGUOUS/UNCONFIRMED/UNKNOWN，仅供对照，不是头条"),
            "by_validation": dict(Counter(r["validation"] for r in rows))}



WATERFALL_ORDER = ["hooked_v4", "three_plus_leg", "coverage_gap", "comparable_matched", "intra_block_neutralised", "unknown"]
WATERFALL_LABELS = {"hooked_v4": "触及 hooked V4 池", "three_plus_leg": "3 腿及以上环路", "coverage_gap": "有腿池不在 watchlist（覆盖缺口）",
                    "comparable_matched": "2 腿且匹配到我方块末 episode（可比）",
                    "intra_block_neutralised": "2 腿，与同池块内抹平记录同块且更晚 tx",
                    "unknown": "未知（2 腿、未匹配，原因未知）"}


def classify_incumbent(x: Dict[str, Any], matched_hashes: set, intra_records: List[Dict[str, Any]]) -> str:
    """EXCLUSIVE classes, first match wins: hooked V4 -> 3+ legs -> coverage gap -> matched 2-leg -> intra-block -> unknown."""
    pools = [p.lower() for p in (x.get("pools") or [])]
    if x.get("touches_hooked"):
        return "hooked_v4"
    if (x.get("swap_count") or len(pools)) >= 3 or len(pools) >= 3:
        return "three_plus_leg"
    if x.get("all_legs_in_watchlist") is False:
        return "coverage_gap"
    if (x.get("tx_hash") or "").lower() in matched_hashes:
        return "comparable_matched"
    for r in intra_records:
        if r["block"] == x.get("block_number") and {r["pool_cheap"], r["pool_expensive"]} & set(pools) \
                and r.get("open_tx_index") is not None and x.get("transaction_index") is not None \
                and x["transaction_index"] > r["open_tx_index"]:
            return "intra_block_neutralised"
    return "unknown"


def gas_usd_of(rec: Optional[Dict[str, Any]], eth_usd: Optional[float]) -> Optional[float]:
    if not rec or not eth_usd:
        return None
    g, p = rec.get("gasUsed"), rec.get("effectiveGasPrice")
    if not isinstance(g, int) or not isinstance(p, int):
        return None
    return g * p / 1e18 * eth_usd


def concentration(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Top-1/3/5 txs and top-3 originators (tx.from) shares of the total (value = net where gas is known, else gross)."""
    vals = sorted((i["value"] for i in items), reverse=True)
    tot = sum(vals)
    share = lambda k: (sum(vals[:k]) / tot) if tot > 0 else None
    by_from: Dict[str, float] = defaultdict(float)
    for i in items:
        by_from[i["from"]] += i["value"]
    top_f = sorted(by_from.items(), key=lambda kv: -kv[1])[:3]
    return {"n": len(items), "total_usd": tot, "gas_unknown": sum(1 for i in items if not i["gas_known"]),
            "top1_share": share(1), "top3_share": share(3), "top5_share": share(5),
            "top3_originators": [{"from": a, "value_usd": v} for a, v in top_f],
            "top3_originators_share": (sum(v for _, v in top_f) / tot) if tot > 0 else None}


def gap_waterfall(attr: Optional[Dict[str, Any]], included: List[Dict[str, Any]], intra_records: List[Dict[str, Any]],
                  txmeta: Optional[Dict[str, Dict[str, Any]]], eth_usd: Optional[float],
                  headline_value: float, intra_value: float) -> Dict[str, Any]:
    """Gap between the receipt-confirmed incumbent gross and our headline (net theoretical, block-end clusters).
    Only CONFIRMED + CONFIRMED_SINK incumbents; gas = gasUsed*effectiveGasPrice (txmeta) * ETH/USD; each incumbent falls
    into exactly ONE class (WATERFALL_ORDER).  Shares of the unknown class are NOT estimated."""
    if not attr or not attr.get("incumbents"):
        return {"available": False}
    txmeta = {k.lower(): v for k, v in (txmeta or {}).items()}
    ids = {e["episode_id"] for e in included}
    matched = {(a.get("incumbent_tx_hash") or "").lower() for a in attr.get("episodes", [])
               if a.get("taken_by_incumbent") and a.get("episode_id") in ids}
    conf = [x for x in attr["incumbents"] if (x.get("validation") or {}).get("status") in CONFIRMED_STATUSES]
    rows = {c: {"class": c, "label": WATERFALL_LABELS[c], "count": 0, "gross_usd": 0.0, "gross_null": 0, "gas_usd": 0.0,
                "gas_unknown": 0, "net_usd": 0.0, "net_n": 0} for c in WATERFALL_ORDER}
    for x in conf:
        c = classify_incumbent(x, matched, intra_records)
        r = rows[c]
        g = x.get("gross_profit_usd")
        gas = gas_usd_of(txmeta.get((x.get("tx_hash") or "").lower()), eth_usd)
        r["count"] += 1
        if g is None:
            r["gross_null"] += 1
        else:
            r["gross_usd"] += g
        if gas is None:
            r["gas_unknown"] += 1
        else:
            r["gas_usd"] += gas
        if g is not None and gas is not None:
            r["net_usd"] += g - gas
            r["net_n"] += 1
    tot = {k: sum(r[k] for r in rows.values()) for k in ("count", "gross_usd", "gross_null", "gas_usd", "gas_unknown", "net_usd", "net_n")}
    comp = {k: sum(rows[c][k] for c in ("comparable_matched", "intra_block_neutralised", "unknown"))
            for k in ("count", "gross_usd", "gross_null", "gas_usd", "gas_unknown", "net_usd", "net_n")}
    comp["label"] = "可比分母：2 腿、非 hook、所有腿池在 watchlist（= 类 4+5+6）的对手净额"
    rows["comparable_matched"]["label_note"] = "匹配到我方块末 episode"
    # concentration (M2): per-tx value = net where gas is known, else gross
    def item(x):
        g = x.get("gross_profit_usd")
        if g is None:
            return None
        gas = gas_usd_of(txmeta.get((x.get("tx_hash") or "").lower()), eth_usd)
        return {"tx": x.get("tx_hash"), "from": (x.get("invoker_from") or "").lower(), "value": g - (gas or 0.0),
                "gas_known": gas is not None}
    all_items = [i for i in map(item, conf) if i]
    hooked_items = [i for i, x in ((item(x), x) for x in conf) if i and x.get("touches_hooked")]
    other = [x for x in attr["incumbents"] if (x.get("validation") or {}).get("status") not in CONFIRMED_STATUSES]
    listed = {}
    for st in ALL_STATUSES:
        if st in CONFIRMED_STATUSES:
            continue
        g = [x for x in other if (x.get("validation") or {}).get("status", "UNKNOWN") == st]
        us = [x["gross_profit_usd"] for x in g if x.get("gross_profit_usd") is not None]
        listed[st] = {"count": len(g), "gross_usd": sum(us), "gross_null": len(g) - len(us)}
    return {"available": True, "order": WATERFALL_ORDER,
            "comparable_denominator": comp,
            "matched_to_our_block_end_episodes": {k: rows["comparable_matched"][k] for k in ("count", "gross_usd", "gas_usd", "net_usd", "net_n")},
            "concentration_all_confirmed": concentration(all_items), "concentration_hooked_confirmed": concentration(hooked_items),
            "listed_separately_not_in_totals": listed,
            "classes": [rows[c] for c in WATERFALL_ORDER], "total": tot, "eth_usd": eth_usd,
            "our_headline_net_theoretical_usd": headline_value, "our_intra_block_value_usd": intra_value,
            "note": "类别互斥，按 order 顺序取第一个命中；gas 缺失的笔数计入 gas_unknown，净额仅对毛利与 gas 都已知的笔累加；未知类不估算份额；"
                    "incumbent 毛利=回执确认净流入折 USD，头条为引擎净理论值（已扣 gas/税）。"}


CAVEATS = [
    "引擎在 fee untrusted/unresolved 时 try_signal 返回 None：这类机会在 decisions 中不可见（不在 episode 内，也不在漏斗内）。",
    "决策粒度为区块：块内被对手吃掉的机会（lag=0）不可见；episode 要到下一次触及该池才会被判关闭。",
    "峰值净利合计为各 episode 峰值之和；共享同一池的 episode 非独立（未去重），金额偏高。",
    "hook_unmodeled 池仅用于排序，已从总判剔除并单列。",
    "未开启的 key 若最后一次触及的估值不可用，不会建 episode（计数见 episode_builder.dropped_unopened_uncertain）。",
    "块内抹平记录未按 hook/tick 标记过滤（仅按 gate 逐池、已知坏池、税过滤），其金额只作参考。",
    "tick 校验为样本比对（流动性净值与 bitmap 字），非全表；方向未与引擎价格朝向交叉校验（direction_verified）。",
]


ONCHAIN_AGREE_MIN = 0.95


def load_onchain_quotes(path: Path) -> List[Dict[str, Any]]:
    rows = []
    op = gzip.open if str(path).endswith(".gz") else open
    with op(path, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _onchain_clusters(rows: List[Dict[str, Any]]) -> List[float]:
    """Positive-net rows of the same block that share a pool are ONE dislocation: value = MAX net of the group."""
    by_block: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if r.get("net_usd") is not None and r["net_usd"] > 0:
            by_block[r["block"]].append(r)
    vals: List[float] = []
    for _b, rs in by_block.items():
        edges = []
        owner: Dict[str, int] = {}
        for i, r in enumerate(rs):
            for p in (r["pool_cheap"], r["pool_expensive"]):
                if p in owner:
                    edges.append((owner[p], i))
                else:
                    owner[p] = i
        for g in _uf_groups(len(rs), edges):
            vals.append(max(rs[i]["net_usd"] for i in g))
    return vals


def _val_stats(vals: List[float]) -> Dict[str, Any]:
    return {"clusters": len(vals), "value_sum_usd": sum(vals), "p50_usd": compute_linear_percentile(vals, 50),
            "p90_usd": compute_linear_percentile(vals, 90)}


def onchain_quotes_section(rows: List[Dict[str, Any]], stats: Optional[Dict[str, Any]], versions: Any = None,
                           static_min_blocks: int = 600) -> Dict[str, Any]:
    """Section "链上精确报价（旁路）": all amounts THEORETICAL (eth_call round trip, not extrapolated)."""
    from tools.chain_census.onchain_stock_flow import assumed_fee_field_missing, malformed_quote_rows
    malformed = malformed_quote_rows(rows)
    pre_signal = [r for r in rows if r.get("status") == "QUOTED" and isinstance(r.get("head"), int)
                  and not isinstance(r.get("head"), bool) and isinstance(r.get("block"), int)
                  and not isinstance(r.get("block"), bool) and r["head"] < r["block"]]
    pre_signal_net = sum(float(r["net_usd"]) for r in pre_signal if isinstance(r.get("net_usd"), (int, float))
                         and not isinstance(r.get("net_usd"), bool))
    rows = [r for r in rows if r not in pre_signal]
    def is_assumed_fee(r: Dict[str, Any]) -> bool:
        vals = [r.get("v2_fee_assumed"), (r.get("venue_cheap") or {}).get("v2_fee_assumed"),
                (r.get("venue_expensive") or {}).get("v2_fee_assumed")]
        return any(v is True or (isinstance(v, list) and any(v)) for v in vals) or any(r.get("v2_fee_assumed_legs") or [])
    missing_assumed = [r for r in rows if r.get("status") == "QUOTED" and assumed_fee_field_missing(r)]
    assumed_rows = [r for r in rows if r.get("status") == "QUOTED" and (is_assumed_fee(r) or r in missing_assumed)]
    verified_rows = [r for r in rows if r.get("status") == "QUOTED" and not is_assumed_fee(r) and r not in missing_assumed]
    breakdown_unknown_rows = {"by_pool": 0, "by_venue_combo": 0}
    def oq_assumed_breakdown(field):
        values: Dict[str, float] = defaultdict(float)
        for row in assumed_rows:
            net = row.get("net_usd")
            if not isinstance(net, (int, float)) or net <= 0:
                continue
            if field == "pools":
                keys = row.get("pools") or [p for p in (row.get("pool_cheap"), row.get("pool_expensive")) if p]
                if not keys:
                    keys = ["UNKNOWN"]
                    breakdown_unknown_rows["by_pool"] += 1
            elif field == "venue_combo":
                combo = row.get("venue_combo")
                if not combo:
                    vc, ve = row.get("venue_cheap") or {}, row.get("venue_expensive") or {}
                    venues = [vc.get("venue"), ve.get("venue")]
                    combo = "+".join(str(v) for v in venues) if all(venues) else None
                if not combo:
                    breakdown_unknown_rows["by_venue_combo"] += 1
                keys = [combo or "UNKNOWN"]
            else:
                keys = [row.get(field) or "UNKNOWN"]
            for key in keys:
                values[str(key)] += float(net)
        return dict(sorted(values.items(), key=lambda kv: (-kv[1], kv[0])))
    quoted = [r for r in verified_rows if
              (r.get("category") == CONTROL_NAME or
               (isinstance(r.get("head"), int) and not isinstance(r.get("head"), bool)
                and isinstance(r.get("net_usd"), (int, float)) and not isinstance(r.get("net_usd"), bool)
                and r.get("pool_cheap") and r.get("pool_expensive")))]
    cats: Dict[str, Any] = {}
    names = sorted({r.get("category") for r in rows if r.get("category")} |
                   set(((stats or {}).get("by_category") or {}).keys()))
    for c in names:
        rc_verified = [r for r in quoted if r.get("category") == c]
        rc = [r for r in rows if r.get("status") == "QUOTED" and r not in missing_assumed
              and r.get("category") == c and (r.get("category") == CONTROL_NAME or
              (isinstance(r.get("head"), int) and not isinstance(r.get("head"), bool)
               and isinstance(r.get("net_usd"), (int, float)) and not isinstance(r.get("net_usd"), bool)
               and r.get("pool_cheap") and r.get("pool_expensive")))]
        st = ((stats or {}).get("by_category") or {}).get(c) or {}
        pos_g = [r for r in rc_verified if r.get("gross_usd") is not None and r["gross_usd"] > 0]
        pos_n = [r for r in rc_verified if r.get("net_usd") is not None and r["net_usd"] > 0]
        known = [r for r in pos_g if r.get("still_positive_next_block") is not None]
        sc = Counter(r.get("status") for r in rows if r.get("category") == c)
        pre_cat = sum(1 for r in pre_signal if r.get("category") == c)
        eligible = st.get("unique_eligible")
        assumed_cat = [r for r in assumed_rows if r.get("category") == c]
        cats[c] = {"status_counts": dict(sc), "quoted": len(rc), "eligible_unique": eligible,
                   "coverage": (len(rc) / eligible) if isinstance(eligible, (int, float)) and eligible else st.get("coverage"),
                   "pre_signal_rows": pre_cat,
                   "assumed_fee": {"rows": len(assumed_cat), "positive_net": sum(1 for r in assumed_cat if isinstance(r.get("net_usd"), (int, float)) and r["net_usd"] > 0)},
                   "positive_gross": len(pos_g), "positive_net": len(pos_n), "clusters": _val_stats(_onchain_clusters(rc)),
                   "next_block_known": len(known),
                   "next_block_still_positive_share": (sum(1 for r in known if r["still_positive_next_block"]) / len(known)) if known else None}
    hr = Counter()
    hr_pairs = set()
    for r in rows:
        if r.get("status") == "HOOK_REVERT" and isinstance(r.get("revert"), dict):
            rv = r["revert"]
            hr[(rv.get("hook_address"), rv.get("hook_selector"), rv.get("inner_reason_selector"))] += 1
            hr_pairs.add((r["pool_cheap"], r["pool_expensive"]))
    hooked_ok = {(r["pool_cheap"], r["pool_expensive"]) for r in quoted if r.get("category") == "HOOKED"}
    hook_sec = {"label": "HOOK_REVERT = hook 拒绝我方调用者（可能为白名单/限制交易者），对我方不可达",
                "hook_revert_rows": sum(hr.values()), "hook_revert_pairs": len(hr_pairs),
                "hooked_pairs_quoted_ok": len(hooked_ok),
                "top20": [{"hook_address": k[0], "hook_selector": k[1], "inner_reason_selector": k[2], "rows": v}
                          for k, v in hr.most_common(20)]}
    non_ctl = [r for r in quoted if r.get("category") != CONTROL_NAME]
    pos_all = [r for r in non_ctl if r.get("gross_usd") is not None and r["gross_usd"] > 0]
    known_all = [r for r in pos_all if r.get("still_positive_next_block") is not None]
    ctl = [r for r in quoted if r.get("category") == CONTROL_NAME and isinstance(r.get("engine_compare"), dict)]
    rels, agree, n_cmp = [], 0, 0
    for r in ctl:
        ec = r["engine_compare"]
        e, q = ec.get("engine_gross_raw"), ec.get("quoter_gross_raw")
        if e is None or q is None:
            continue
        n_cmp += 1
        rels.append(abs(q - e) / max(abs(e), 1))
        agree += 1 if ((q > 0) == (e > 0)) else 0
    rate = (agree / n_cmp) if n_cmp else None
    flags = ["ONCHAIN_ROWS_MALFORMED"] if malformed["total"] else []
    if pre_signal:
        flags.append("ONCHAIN_PRE_SIGNAL_ROWS")
    if rate is not None and rate < ONCHAIN_AGREE_MIN:
        flags.append("ONCHAIN_QUOTER_DISAGREES")
    cons = {"n_compared": n_cmp, "degenerate": n_cmp < DEGENERATE_N, "sign_agreement": rate,
            "rel_diff_p50": compute_linear_percentile(rels, 50), "rel_diff_p90": compute_linear_percentile(rels, 90),
            "threshold": ONCHAIN_AGREE_MIN,
            "note": "对照组：同一 amount_in 上链上 gross（原始单位）对引擎 expected_gross_profit；符号一致=同为>0或同为<=0；"
                    "报价币两可（如 WETH/USDG 对）的信号不参与"}
    sec = {"available": True, "flags": flags, "degraded": bool(flags), "by_category": cats,
           "non_control_total": {"quoted": len(non_ctl), "positive_gross": len(pos_all),
                                 "clusters": _val_stats(_onchain_clusters(non_ctl)),
                                 "next_block_known": len(known_all),
                                 "next_block_still_positive_share": (sum(1 for r in known_all if r["still_positive_next_block"]) / len(known_all)) if known_all else None},
           "control_consistency": cons, "hook_revert": hook_sec, "stats": stats,
           "assumed_fee": {"rows": len(assumed_rows), "positive_gross": sum(1 for r in assumed_rows if isinstance(r.get("gross_usd"), (int, float)) and r["gross_usd"] > 0),
                           "positive_net": sum(1 for r in assumed_rows if isinstance(r.get("net_usd"), (int, float)) and r["net_usd"] > 0),
                           "flow_value_usd": 0.0, "stock_value_usd": 0.0,
                           "breakdown_unknown_rows": breakdown_unknown_rows,
                           "breakdown": {"by_category": oq_assumed_breakdown("category"),
                                         "by_venue_combo": oq_assumed_breakdown("venue_combo"),
                                         "by_pool": oq_assumed_breakdown("pools")},
                           "top20": sorted([{"net_usd": r.get("net_usd"), "pool_cheap": r.get("pool_cheap"), "pool_expensive": r.get("pool_expensive"), "block": r.get("block")} for r in assumed_rows if isinstance(r.get("net_usd"), (int, float)) and r["net_usd"] > 0], key=lambda x: -x["net_usd"])[:20],
                           "assumed_field_missing_rows": len(missing_assumed)},
           "pre_signal_state": {"rows": len(pre_signal), "reference_net_usd": pre_signal_net},
           "malformed_rows": malformed,
           "caveat": "全部为理论值（eth_call 精确往返，hook 在 eth_call 内真实执行；hook 额外 gas 未建模时净利偏高）；"
                     "块末仍开=下一块重报同 size 的近似；仅采集窗口内，不外推；deciding 池取状态版本较旧者，流量可能偏低。"}
    if stats is not None:
        stats_view = dict(stats)
        by_stats = dict(stats.get("by_category") or {})
        for cat, data in cats.items():
            stv = dict(by_stats.get(cat) or {})
            stv.update({"quoted": data["quoted"], "coverage": data["coverage"], "pre_signal_rows": data["pre_signal_rows"]})
            by_stats[cat] = stv
        stats_view["by_category"] = by_stats
        stats_view["pre_signal_rows"] = len(pre_signal)
        sec["stats"] = stats_view
    if versions is not None:
        from tools.chain_census.onchain_stock_flow import stock_flow
        sec["stock_flow"] = stock_flow([r for r in verified_rows if r.get("category") != CONTROL_NAME], versions, static_min_blocks)
        af = stock_flow(assumed_rows, versions, static_min_blocks, _partition_assumed=False)
        sec["assumed_fee"].update({"flow_value_usd": af["flow"]["value_sum_usd"],
                                   "stock_value_usd": af["stock"]["value_sum_usd"]})
        sec["assumed_fee"]["breakdown"].update({"flow": af["flow"], "stock": af["stock"]})
    else:
        sec["stock_flow"] = {"available": False, "reason": "NO_SHARDS（未给 --shards-dir，无法按池状态版本区分存量/流量）"}
        flags.append("SHARDS_MISSING")
        sec["assumed_fee"]["flow_value_usd"] = sum(r["net_usd"] for r in assumed_rows if isinstance(r.get("net_usd"), (int, float)) and r["net_usd"] > 0)
        sec["assumed_fee"]["breakdown"].update({"positive_net_rows": sec["assumed_fee"]["flow_value_usd"]})
    sec["malformed_rows"] = malformed
    sec["flags"] = flags
    sec["degraded"] = bool(flags)
    prefix = f"[降级: {', '.join(flags)}] " if flags else ""
    tot = sec["non_control_total"]
    sec["conclusion"] = (
        f"{prefix}非对照类别共被报价 {tot['quoted']} 条，毛利>0 {tot['positive_gross']} 条；按(池,块)去重后簇 {tot['clusters']['clusters']} 个，"
        f"净利簇值合计 {tot['clusters']['value_sum_usd']:.6g} USD（理论值）；对照一致性 n={n_cmp}，符号一致率 "
        f"{('%.1f%%' % (rate * 100)) if rate is not None else 'n/a'}。")
    sf = sec["stock_flow"]
    if sf["available"]:
        sec["conclusion"] += (f" 存量/流量拆分：流量 {sf['flow']['items']} 项合计 {sf['flow']['value_sum_usd']:.6g} USD；"
                              f"STATIC_INVENTORY 存量 {sf['stock']['items']} 项一次性合计 {sf['stock']['value_sum_usd']:.6g} USD（不计入流量）。"
                              "上面的 non_control_total 簇值未去除存量，停放池会被重复累加，仅作旧口径参考。")
    else:
        sec["conclusion"] = prefix + "[未区分存量/流量: " + sf["reason"] + "] " + sec["conclusion"][len(prefix):]
    if sec["assumed_fee"]["rows"] or sec["assumed_fee"]["assumed_field_missing_rows"]:
        sec["conclusion"] += (f" assumed 假设费率独立桶 {sec['assumed_fee']['rows']} 条，正净利流量 {sec['assumed_fee']['flow_value_usd']:.6g} USD；"
                              f"旧行缺 assumed 字段 {sec['assumed_fee']['assumed_field_missing_rows']} 条，按 ASSUMED_FIELD_MISSING 保守隔离。")
    return sec


def tri_quotes_section(rows: List[Dict[str, Any]], stats: Optional[Dict[str, Any]], versions: Any = None,
                       static_min_blocks: int = 600, gap_waterfall_sec: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Section "三角环路（链上精确报价）": tri_scanner rows, all amounts THEORETICAL (one eth_call per cycle, all sizes)."""
    quoted_all = [r for r in rows if r.get("status") == "QUOTED"]
    pre_signal = [r for r in quoted_all if isinstance(r.get("head"), int) and not isinstance(r.get("head"), bool)
                  and isinstance(r.get("trigger_block", r.get("block")), int)
                  and r["head"] < r.get("trigger_block", r.get("block"))]
    pre_signal_net = sum(float(r["net_usd"]) for r in pre_signal if isinstance(r.get("net_usd"), (int, float))
                         and not isinstance(r.get("net_usd"), bool))
    quoted = [r for r in quoted_all if r not in pre_signal]
    def is_assumed_fee(r: Dict[str, Any]) -> bool:
        val = r.get("v2_fee_assumed")
        return val is True or (isinstance(val, list) and any(val)) or any(r.get("v2_fee_assumed_legs") or [])
    def is_inferred_fee(r: Dict[str, Any]) -> bool:
        return any(r.get("v2_fee_inferred_legs") or []) or "INFERRED" in (r.get("v2_fee_source_legs") or [])
    assumed_rows = [r for r in quoted if is_assumed_fee(r)]
    inferred_rows = [r for r in quoted if not is_assumed_fee(r) and is_inferred_fee(r)]
    verified_rows = [r for r in quoted if not is_assumed_fee(r) and not is_inferred_fee(r)]
    quoted = verified_rows
    verified_status = Counter(r.get("status") for r in rows if not is_assumed_fee(r) and not is_inferred_fee(r))
    assumed_status = Counter(r.get("status") for r in rows if is_assumed_fee(r))
    inferred_status = Counter(r.get("status") for r in rows if not is_assumed_fee(r) and is_inferred_fee(r))
    pos_g = [r for r in quoted if r.get("gross_usd") is not None and r["gross_usd"] > 0]
    pos_n = [r for r in quoted if r.get("net_usd") is not None and r["net_usd"] > 0]
    known = [r for r in pos_g if r.get("still_positive_next_block") is not None]
    sc = Counter(r.get("status") for r in rows)
    hr, assumed_hr = Counter(), Counter()
    for r in rows:
        rv = r.get("revert")
        inner = rv.get("inner") if isinstance(rv, dict) else None
        if isinstance(inner, dict) and inner.get("status") == "HOOK_REVERT":
            (assumed_hr if is_assumed_fee(r) else hr)[inner.get("hook_address")] += 1
    stats_view = dict(stats or {})
    if stats_view:
        eligible_total = stats_view.get("enumerated_eligible")
        if isinstance(eligible_total, (int, float)) and eligible_total > 0:
            prior_quoted = stats_view.get("quoted_total", len(quoted_all))
            stats_view["quoted_total"] = max(0, prior_quoted - len(pre_signal))
            stats_view["coverage_cycles"] = stats_view["quoted_total"] / eligible_total
        stats_view["pre_signal_rows"] = len(pre_signal)
    sec: Dict[str, Any] = {
        "available": True, "rows": len(rows), "status_counts": dict(sc),
        "verified_status_counts": dict(verified_status), "inferred_status_counts": dict(inferred_status),
        "assumed_status_counts": dict(assumed_status), "quoted": len(quoted),
        "inferred_fee": {"rows": len(inferred_rows), "positive_profit_rows": sum(1 for r in inferred_rows if r.get("net_usd", 0) > 0),
                          "positive_net_usd": sum(float(r.get("net_usd", 0)) for r in inferred_rows if isinstance(r.get("net_usd"), (int, float)))},
        "positive_gross": len(pos_g), "positive_net": len(pos_n),
        "next_block_known": len(known),
        "next_block_still_positive_share": (sum(1 for r in known if r["still_positive_next_block"]) / len(known)) if known else None,
        "hook_revert": {"label": "HOOK_REVERT = hook 拒绝我方调用者（可能为白名单/限制交易者），对我方不可达",
                        "rows": sum(hr.values()), "top10_hook_address": [{"hook_address": k, "rows": v} for k, v in hr.most_common(10)],
                        "assumed_fee": {"rows": sum(assumed_hr.values()), "top10_hook_address": [{"hook_address": k, "rows": v} for k, v in assumed_hr.most_common(10)]}},
        "stats": stats_view if stats is not None else None}
    sec["pre_signal_state"] = {"rows": len(pre_signal), "reference_net_usd": pre_signal_net}
    sec["flags"] = ["ONCHAIN_PRE_SIGNAL_ROWS"] if pre_signal else []
    detail = None
    if versions is not None:
        from tools.chain_census.onchain_stock_flow import stock_flow_cycles
        sf = stock_flow_cycles(quoted + inferred_rows + assumed_rows, versions, static_min_blocks)
        detail = sf.pop("flow_items_detail")
        sec["stock_flow"] = sf
        items = [{"value": d["value"], "venue_combo": d["venue_combo"], "hooked_legs": d["hooked_legs"], "tokens": d["tokens"]}
                 for d in detail]
        basis = "flow"
    else:
        sec["stock_flow"] = {"available": False, "reason": "NO_SHARDS（未给 --shards-dir，无法按池状态版本区分存量/流量）"}
        items = [{"value": r["net_usd"], "venue_combo": r.get("venue_combo"), "hooked_legs": r.get("hooked_legs"),
                  "tokens": r.get("tokens")} for r in pos_n]
        basis = "all_positive_net_rows_not_deduped"
    assumed_pos = sorted((r for r in assumed_rows if isinstance(r.get("net_usd"), (int, float)) and r["net_usd"] > 0),
                         key=lambda r: (-r["net_usd"], tuple(r.get("pools") or [])))
    assumed_sf = sec["stock_flow"].get("assumed_fee", {}) if sec["stock_flow"].get("available") else {}
    def middle_tokens(tokens):
        tokens = tokens or []
        if not tokens:
            return []
        base = str(tokens[0]).lower()
        return [token for token in tokens[1:] if str(token).lower() != base]

    def assumed_breakdown(field):
        buckets = defaultdict(list)
        for r in assumed_pos:
            key = r.get(field)
            if field == "tokens":
                for token in middle_tokens(key):
                    buckets[str(token)].append(float(r["net_usd"]))
            elif field == "pools":
                for pool in key or []:
                    buckets[str(pool)].append(float(r["net_usd"]))
            else:
                buckets[str(key)].append(float(r["net_usd"]))
        return {k: {"items": len(v), "value_sum_usd": sum(v)} for k, v in buckets.items()}
    sec["assumed_fee"] = {"rows": len(assumed_rows), "positive_profit_rows": len(assumed_pos),
                          "flow_value_usd": assumed_sf.get("flow_value_usd", sum(r["net_usd"] for r in assumed_pos)),
                          "stock_value_usd": assumed_sf.get("stock_value_usd", 0.0),
                          "breakdown": {"by_hooked_legs": assumed_breakdown("hooked_legs"),
                                        "by_venue_combo": assumed_breakdown("venue_combo"),
                                        "middle_tokens": assumed_breakdown("tokens"),
                                        "top_pools": dict(sorted(assumed_breakdown("pools").items(),
                                                                  key=lambda kv: -kv[1]["value_sum_usd"])[:10])},
                          "top20_cycles": [{"net_usd": r["net_usd"], "pools": r.get("pools"), "tokens": r.get("tokens"),
                                            "venue_combo": r.get("venue_combo"), "head": r.get("head"),
                                            "trigger_block": r.get("trigger_block")} for r in assumed_pos[:20]]}
    from tools.chain_census.onchain_stock_flow import malformed_quote_rows
    sec["malformed_rows"] = malformed_quote_rows(rows, cycle=True)
    by_h: Dict[Any, List[float]] = defaultdict(list)
    by_v: Dict[Any, List[float]] = defaultdict(list)
    by_tok: Dict[str, List[float]] = defaultdict(list)
    for it in items:
        by_h[it["hooked_legs"]].append(it["value"])
        by_v[it["venue_combo"]].append(it["value"])
        for t in middle_tokens(it["tokens"]):
            by_tok[t].append(it["value"])
    ag = lambda d: {str(k): {"items": len(v), "value_sum_usd": sum(v)} for k, v in sorted(d.items(), key=lambda kv: -sum(kv[1]))}
    top_tok = sorted(by_tok.items(), key=lambda kv: (-sum(kv[1]), kv[0]))[:10]
    sec["breakdown"] = {"basis": basis, "by_hooked_legs": ag(by_h), "by_venue_combo": ag(by_v),
                        "middle_tokens_top10": [{"token": k, "items": len(v), "value_sum_usd": sum(v)} for k, v in top_tok],
                        "middle_tokens_note": "每个环路对其两个中间币各计一次，各币数值不可相加"}
    inc = None
    if gap_waterfall_sec and gap_waterfall_sec.get("available"):
        c3 = next((c for c in gap_waterfall_sec.get("classes", []) if c.get("class") == "three_plus_leg"), None)
        if c3:
            inc = {"count": c3["count"], "gross_usd": c3["gross_usd"], "net_usd": c3["net_usd"], "net_n": c3["net_n"],
                   "note": "对手 3 腿及以上的窗口内已实现值（回执确认），与我方理论三角值并列展示，口径不同，不得相加"}
    sec["incumbent_three_plus_leg"] = inc
    sf = sec["stock_flow"]
    c = (f"已验证费率三角环路被报价 {len(quoted)} 条，毛利>0 {len(pos_g)} 条，净利>0 {len(pos_n)} 条；"
         f"下一块净利仍正占比 {('%.1f%%' % (sec['next_block_still_positive_share'] * 100)) if known else 'n/a'}（已知 {len(known)}）。")
    if sf["available"]:
        c += (f" 存量/流量拆分：流量 {sf['flow']['items']} 项合计 {sf['flow']['value_sum_usd']:.6g} USD；"
              f"STATIC_INVENTORY 存量 {sf['stock']['items']} 项一次性合计 {sf['stock']['value_sum_usd']:.6g} USD（不计入流量）。")
    else:
        c = "[未区分存量/流量: " + sf["reason"] + "] " + c
    sec["conclusion"] = c
    sec["caveat"] = ("全部为理论值（eth_call 精确三腿报价，hook 在 eth_call 内真实执行）；gas 为 ESTIMATE（2 腿中位 x 1.5），hook gas 未建模时净利偏高；"
                     "块末仍开=下一块复报最优 size 的近似；仅采集窗口内，不外推；与对手 3 腿净利并列，不得相加。")
    return sec


CONTROL_NAME = "CONTROL"


def _degrade(rep: Dict[str, Any]) -> None:
    """Every auto-generated headline sentence gets a degradation prefix naming the active report flags."""
    fl = rep.get("report_flags") or []
    if not fl:
        return
    pre = f"[降级: {', '.join(fl)}] "
    for holder in (rep.get("clusters"), rep.get("attribution"), rep.get("overall"),
                   rep.get("chainwide_realized"), rep.get("tri_quotes")):
        if isinstance(holder, dict) and isinstance(holder.get("conclusion"), str):
            holder["conclusion"] = pre + holder["conclusion"]


def build_report(decisions: Path, gate: Optional[Dict[str, Any]], attr: Optional[Dict[str, Any]],
                 venues: Dict[str, Tuple[str, str]], warn=print, metrics_path: Optional[Path] = None,
                 whitelist: Optional[set] = None, registry_path: Optional[Path] = None,
                 watchlist: Optional[Dict[str, Any]] = None, live_min_pool_usd_volume: float = 1000.0,
                 pool_verdicts: Optional[Dict[str, str]] = None, shards_dir: Optional[Path] = None,
                 exclude_pools: Optional[Dict[str, str]] = None, bucket_seconds: float = 3600.0,
                 txmeta: Optional[Dict[str, Dict[str, Any]]] = None, eth_usd: Optional[float] = None,
                 onchain_quotes: Optional[Path] = None, onchain_stats: Optional[Path] = None,
                 static_min_blocks: int = 600, recon_cfg: Optional[Dict[str, Any]] = None,
                 tri_quotes: Optional[Path] = None, tri_stats: Optional[Path] = None) -> Dict[str, Any]:
    attr_flags = list(((attr or {}).get("summary") or {}).get("flags") or [])
    eps, cov, flags, shard_ranges, gaps = load_episodes(decisions, shards_dir, warn=warn)
    if "ATTRIBUTION_LOW_COVERAGE" in attr_flags:
        flags.append("ATTRIBUTION_LOW_COVERAGE")
    if "EPISODES_UNFILTERED" in attr_flags:
        flags.append("EPISODES_UNFILTERED")
    if gate:
        unhealthy = [v for v, g in (gate.get("venues") or {}).items()
                     if g.get("total") and g.get("rate", 1.0) < 0.99]
        if unhealthy:
            flags.append("VENUE_UNHEALTHY")      # health indicator only: exclusion is per-episode, unchanged
    annotate_episodes(eps, whitelist)
    annotate_volume(eps, watchlist, live_min_pool_usd_volume)
    annotate_tick_spans(eps, gate, venues)
    anypos_eps = cov.pop("anypos_episodes", [])
    reasons = {id(e): gate_exclusion_reason(e, gate, pool_verdicts) for e in eps}
    exclude_pools = {k.lower(): v for k, v in (exclude_pools or {}).items()}

    def bad_reason(pa, pb):
        return exclude_pools.get(pa) or exclude_pools.get(pb)
    gate_pass0 = [e for e in eps if reasons[id(e)] is None]
    kb_reason = {id(e): bad_reason(e["pool_cheap"], e["pool_expensive"]) for e in gate_pass0}
    known_bad = [e for e in gate_pass0 if kb_reason[id(e)]]
    gate_pass = [e for e in gate_pass0 if not kb_reason[id(e)]]
    excluded = [e for e in eps if reasons[id(e)] is not None]
    excluded_by_reason = dict(Counter(reasons[id(e)] for e in excluded))
    tick_section = tick_span_section(gate_pass)
    tick_unverified = [e for e in gate_pass if e["tick_flag"]]
    verified_eps = [e for e in gate_pass if not e["tick_flag"]]
    hook_excl = [e for e in verified_eps if e.get("hook_unmodeled")]
    hook_ok = [e for e in verified_eps if not e.get("hook_unmodeled")]
    # unverified tax (peak OR any positive signal not KNOWN) is excluded from ALL value metrics until verified
    tax_excl = [e for e in hook_ok if e.get("tax_unknown_any") or not e.get("tax_known")]
    included = [e for e in hook_ok if not (e.get("tax_unknown_any") or not e.get("tax_known"))]
    window_end = cov["to_block"]
    clusters = build_clusters(included, window_end)
    cluster_sec = cluster_section(clusters, included)
    gate_ok_intra = [r for r in cov["intra_block"]
                     if gate_exclusion_reason({"pool_cheap": r["pool_cheap"], "pool_expensive": r["pool_expensive"]}, gate, pool_verdicts) is None]
    intra_kb = [r for r in gate_ok_intra if bad_reason(r["pool_cheap"], r["pool_expensive"])]
    intra_clean = [r for r in gate_ok_intra if not bad_reason(r["pool_cheap"], r["pool_expensive"])]
    intra_tax = [r for r in intra_clean if not r.get("tax_known")]
    intra_ok = [r for r in intra_clean if r.get("tax_known")]
    intra_sec = intra_block_section(intra_ok)
    intra_sec["total_before_gate"] = len(cov["intra_block"])
    anypos_ok = [e for e in anypos_eps if gate_exclusion_reason(e, gate, pool_verdicts) is None]
    attr_sec = attribution_section(included, attr)
    block_times, time_src = _block_times(cov, shards_dir)
    time_series = build_time_series(clusters, intra_ok, included, attr, block_times, bucket_seconds, time_src)
    avt = actual_vs_theoretical(included, attr)
    cluster_attr = cluster_attribution(clusters, attr)
    cluster_avt = cluster_actual_vs_theoretical(clusters, attr)
    waterfall = gap_waterfall(attr, included, cov["intra_block"], txmeta, eth_usd, cluster_sec["value_sum"],
                              intra_sec["post_dedup"]["value_sum_usd"])
    if cov["logindex_inversions"] > 0:
        flags.append("LOGINDEX_NOT_MONOTONIC")
    if attr_sec.get("episode_id_mismatch"):
        flags.append("EPISODE_ID_MISMATCH")
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for e in included:
        groups[_combo(e, venues)].append(e)
    hook = {"hook_unmodeled": hook_excl, "hook_modeled_or_none": included}
    lines = cov["lines"]
    unknown_pool = cov["skip_reasons"].get("unknown_pool", 0)
    nblocks = (cov["to_block"] - cov["from_block"] + 1) if cov["from_block"] is not None else 0
    span = None
    if cov["first_recv_ns"] is not None and cov["last_recv_ns"] is not None:
        span = (cov["last_recv_ns"] - cov["first_recv_ns"]) / 1e9
    rep = {
        "from_block": cov["from_block"], "to_block": cov["to_block"], "blocks": nblocks,
        "window_seconds": span, "window_seconds_source": "recv_ns" if span is not None else None,
        "window_seconds_estimate_from_blocks": nblocks * SECONDS_PER_BLOCK_ESTIMATE,
        "engine_flags": engine_flags(metrics_path),
        "report_flags": flags,
        "shards_coverage": {"shards_given": bool(shards_dir), "gaps": gaps, "ranges_n": len(shard_ranges),
                            "join_misses": cov["join_misses"], "touch_filter_active": cov["touch_filter_active"],
                            "ignored_non_touch_lines": cov["ignored_non_touch_lines"]},
        "schema_missing_block_lines": cov["schema_missing_block"],
        "hook_unmodeled_excluded": episode_metrics(hook_excl),
        "episodes_excluded_by_reason": excluded_by_reason,
        "clusters": {k: v for k, v in cluster_sec.items()},
        "known_bad_pool_excluded": {
            "episodes": len(known_bad), "peak_sum_usd": sum((e.get("peak_net_usd") or 0.0) for e in known_bad),
            "by_reason": dict(Counter(kb_reason[id(e)] for e in known_bad)),
            "intra_block_records": len(intra_kb), "intra_block_peak_sum_usd": sum(r["peak_net_usd"] for r in intra_kb),
            "items": [{"episode_id": e["episode_id"], "pools": [e["pool_cheap"], e["pool_expensive"]],
                       "reason": kb_reason[id(e)], "peak_net_usd": e.get("peak_net_usd")} for e in known_bad[:50]],
            "note": "触及已知坏池的 episode/簇不计入任何头条指标，单列于此"},
        "tax_unverified": {"label": "未核实税，不计入", "episodes": len(tax_excl),
                           "peak_sum_usd": sum((e.get("peak_net_usd") or 0.0) for e in tax_excl),
                           "clusters": len(build_clusters(tax_excl, window_end)),
                           "cluster_value_sum_usd": sum(c["value_usd"] for c in build_clusters(tax_excl, window_end)),
                           "intra_block_records": len(intra_tax), "intra_block_peak_sum_usd": sum(r["peak_net_usd"] for r in intra_tax)},
        "time_series": time_series,
        "cluster_attribution": cluster_attr,
        "episode_builder": {"dropped_unopened_uncertain": cov["dropped_unopened_uncertain"],
                            "logindex_inversions": cov["logindex_inversions"]},
        "incumbent_actual_vs_theoretical": avt,
        "cluster_actual_vs_theoretical": cluster_avt,
        "gap_waterfall": waterfall,
        "reconciliation": reconcile.build_reconciliation(attr, **(recon_cfg or {})),
        "chainwide_realized": chainwide.build_chainwide(attr, txmeta, eth_usd, block_times, bucket_seconds, waterfall),
        "intra_block_only": intra_sec,
        "any_positive_in_block": {"label": "SECONDARY DIAGNOSTIC: 块内任一日志为正即算开启（高估可捕获机会与持续时间）",
                                  "metrics": episode_metrics(anypos_ok)},
        "hook_stats": {"signals_with_hook_unmodeled_or_V4_HOOKS_NONZERO": cov["hook_signals"],
                       "distinct_hooked_pools": cov["hook_pools"], "distinct_hooked_pairs": cov["hook_pairs"],
                       "incumbent_hooked": (attr_sec.get("hooked") if attr_sec.get("available") else None)},
        "caveats": CAVEATS,
        "volume_filter": {
            "watchlist_given": watchlist is not None, "threshold_usd": live_min_pool_usd_volume,
            "source": "watchlist usd_volume" if watchlist else None,
            "liquidity_snapshot": (watchlist or {}).get("liquidity_snapshot"),
            "note": "现网 --min-pool-usd-volume 在 judge_pair 内生效（record-all 无信号可标），此处由 watchlist 的 usd_volume 事后判定；census 运行用 --min-pool-usd-volume 0。",
            "episodes_low_pool_volume": sum(1 for e in included if e.get("low_pool_volume")) if watchlist else None,
            "episodes_usd_volume_missing": sum(1 for e in included if e.get("usd_volume_missing")) if watchlist else None},
        "whitelist_given": whitelist is not None,
        "episodes_both_in_whitelist": sum(1 for e in included if e.get("both_in_whitelist")) if whitelist is not None else None,
        "episodes_tax_unknown": sum(1 for e in included if not e.get("tax_known")),
        "gate_status": (gate or {}).get("status", "GATE_NOT_RUN"),
        "gate_flags": (gate or {}).get("flags", []),
        "episodes_total": len(eps), "episodes_excluded_state_unverified": len(excluded),
        "tick_span": tick_section,
        "tick_unverified_metrics": episode_metrics(tick_unverified),
        "episodes_included": len(included),
        "overall": episode_metrics(included),
        "excluded_unverified_metrics": episode_metrics(excluded),
        "by_venue_combo": {k: episode_metrics(v) for k, v in sorted(groups.items())},
        "by_hook_unmodeled": {k: episode_metrics(v) for k, v in hook.items()},
        "funnel": funnel(included, cov["gate_signals"]),
        "attribution": attr_sec,
        "coverage": {
            "log_lines": lines, "unknown_pool_lines": unknown_pool,
            "unknown_pool_ratio": (unknown_pool / lines) if lines else None,
            "window_missing_lines": cov["skip_reasons"].get("window_missing", 0),
            "skip_reason_counts": cov["skip_reasons"],
            "estimate_not_ok_reason_counts": cov["estimate_not_ok_reasons"],
            "record_all_capped_episodes": sum(1 for e in eps if e.get("record_all_capped")),
            "unknown_pool_breakdown": unknown_pool_breakdown(cov["unknown_pool_pools"], cov["unknown_pool_no_pool_field"], registry_path),
            "window_missing_attribution": window_attribution_table(cov["window_attribution"]),
        },
        "no_extrapolation": "金额仅为采集窗口内实际合计，未外推到 24 小时。",
        "state_gate_scope_note": "闸门比对 reserves / sqrtPriceX96 / tick / liquidity；tick 表未比对。",
        "_episodes": eps,
    }
    if onchain_quotes:
        ost = None
        sp = onchain_stats or Path(onchain_quotes).with_name("onchain_quoter_stats.json")
        if Path(sp).exists():
            with open(sp, "r", encoding="utf-8") as f:
                ost = json.load(f)
        orows = load_onchain_quotes(onchain_quotes)
        ver = None
        if shards_dir:
            from tools.chain_census.onchain_stock_flow import build_pool_versions
            ver = build_pool_versions(shards_dir, {p for r in orows for p in (r.get("pool_cheap"), r.get("pool_expensive")) if p})
        rep["onchain_quotes"] = onchain_quotes_section(orows, ost, ver, static_min_blocks)
        if "ONCHAIN_ROWS_MALFORMED" in rep["onchain_quotes"]["flags"] and "ONCHAIN_ROWS_MALFORMED" not in rep["report_flags"]:
            rep["report_flags"].append("ONCHAIN_ROWS_MALFORMED")
        if "ONCHAIN_PRE_SIGNAL_ROWS" in rep["onchain_quotes"]["flags"] and "ONCHAIN_PRE_SIGNAL_ROWS" not in rep["report_flags"]:
            rep["report_flags"].append("ONCHAIN_PRE_SIGNAL_ROWS")
    if tri_quotes:
        tst = None
        tp = tri_stats or Path(tri_quotes).with_name("tri_stats.json")
        if Path(tp).exists():
            with open(tp, "r", encoding="utf-8") as f:
                tst = json.load(f)
        trows = load_onchain_quotes(tri_quotes)
        tver = None
        if shards_dir:
            from tools.chain_census.onchain_stock_flow import build_pool_versions
            tver = build_pool_versions(shards_dir, {p for r in trows for p in (r.get("pools") or [])})
        rep["tri_quotes"] = tri_quotes_section(trows, tst, tver, static_min_blocks, rep.get("gap_waterfall"))
        if rep["tri_quotes"].get("pre_signal_state", {}).get("rows") and "ONCHAIN_PRE_SIGNAL_ROWS" not in rep["report_flags"]:
            rep["report_flags"].append("ONCHAIN_PRE_SIGNAL_ROWS")
    _degrade(rep)
    return rep


def render_md(r: Dict[str, Any]) -> str:
    o, a, c, fu = r["overall"], r["attribution"], r["coverage"], r["funnel"]
    L = [f"# 链上套利机会普查报告",
         f"- 区间: {r['from_block']} .. {r['to_block']}（{r['blocks']} 块；时长 "
         f"{_f(r['window_seconds'])} 秒[{r['window_seconds_source']}]，按块估算 {_f(r['window_seconds_estimate_from_blocks'])} 秒 ESTIMATE）",
         f"- 状态闸门: {r['gate_status']} {r['gate_flags']}；{r['state_gate_scope_note']}",
         f"- 引擎 --census-eager-hooked: {r['engine_flags']['census_eager_hooked']}（{r['engine_flags']['note']}）",
         f"- 池成交量过滤来源: {('watchlist usd_volume，阈值 %s USD，快照 %s' % (r['volume_filter']['threshold_usd'], r['volume_filter']['liquidity_snapshot'])) if r['volume_filter']['watchlist_given'] else '未提供 watchlist'}；"
         f"低成交量 episode {r['volume_filter']['episodes_low_pool_volume']}，其中 usd_volume 缺失 {r['volume_filter']['episodes_usd_volume_missing']}（缺失按低于阈值处理）",
         f"- 输入 sha256: {json.dumps(r.get('inputs_sha256', {}), ensure_ascii=False)}",
         "", "## 头条：机会簇（块末仍开、同池重叠合并、取簇内最大）", r["clusters"]["conclusion"],
         f"- 并列对照：pair 级（去重前，非独立）{r['clusters']['pre_dedup_pair_level']['episodes']} 个 / 峰值之和 {r['clusters']['pre_dedup_pair_level']['peak_sum_usd']:.6g} USD；"
         f"簇级（去重后）{r['clusters']['post_dedup_cluster_level']['clusters']} 个 / {r['clusters']['post_dedup_cluster_level']['value_sum_usd']:.6g} USD",
         f"- 现网会下单的簇: any={r['clusters']['would_order_any']} all={r['clusters']['would_order_all']}（any 口径合计 {r['clusters']['would_order_value_any_usd']:.6g} USD）",
         *[f"- 簇级漏斗 {g}: 全部被挡 {v['all_blocked_clusters']} 个 ({v['all_blocked_value_usd']:.6g} USD)；任一被挡 {v['any_blocked_clusters']} 个 ({v['any_blocked_value_usd']:.6g} USD)"
           for g, v in r["clusters"]["funnel"].items()],
         f"- 块内抹平（不计入可捕获价值）：去重前 {r['intra_block_only']['pre_dedup']['count']} 个 / {r['intra_block_only']['pre_dedup']['peak_sum_usd']:.6g} USD；"
         f"去重后 {r['intra_block_only']['post_dedup']['clusters']} 簇 / {r['intra_block_only']['post_dedup']['value_sum_usd']:.6g} USD；"
         f"同 tx 抹平 {r['intra_block_only']['closed_by_same_tx']}，后续 tx 抹平 {r['intra_block_only']['closed_by_later_tx']}，tx 未知 {r['intra_block_only']['tx_unknown']}；"
         f"log 间隔 p50={_f(r['intra_block_only']['log_gap_p50'])}，tx 间隔 p50={_f(r['intra_block_only']['tx_gap_p50'])}",
         f"- hook 信号统计: {r['hook_stats']}",
         f"- 簇级归因: {r['cluster_attribution']}",
         f"- 去掉前 5 个簇后: {r['clusters']['ex_top5']}",
         f"- 已知坏池排除（不计入任何头条）: {r['known_bad_pool_excluded']['episodes']} 个 episode / {r['known_bad_pool_excluded']['peak_sum_usd']:.6g} USD，按原因 {r['known_bad_pool_excluded']['by_reason']}",
         f"- 未核实税，不计入: {r['tax_unverified']['episodes']} 个 episode / {r['tax_unverified']['peak_sum_usd']:.6g} USD（簇 {r['tax_unverified']['clusters']}，块内抹平 {r['tax_unverified']['intra_block_records']} 个）",
         f"- 按时间桶: {('%s 个桶(%ss，来源 %s)，中位桶 %s，最差桶 %s' % (r['time_series']['n_buckets'], r['time_series']['bucket_seconds'], r['time_series']['time_source'], r['time_series']['median_bucket'], r['time_series']['worst_bucket'])) if r['time_series'].get('available') else '无时间戳来源'}",
         f"- 对手实际毛利 vs 我方理论峰值（回执 CONFIRMED）: {r['incumbent_actual_vs_theoretical'].get('confirmed_only') if r['incumbent_actual_vs_theoretical'].get('available') else 'n/a'}；"
         f"含未校验: {r['incumbent_actual_vs_theoretical'].get('all_matched_unvalidated') if r['incumbent_actual_vs_theoretical'].get('available') else 'n/a'}",
         f"- 差距瀑布（类别互斥，顺序 {' > '.join(WATERFALL_ORDER)}）: " + (
             "; ".join(f"{c['label']}: {c['count']} 笔 毛利 {c['gross_usd']:.6g} gas {c['gas_usd']:.6g} 净 {c['net_usd']:.6g}"
                       for c in r["gap_waterfall"]["classes"]) + f"；合计 {r['gap_waterfall']['total']}；我方头条净理论 {r['gap_waterfall']['our_headline_net_theoretical_usd']:.6g}，块内抹平 {r['gap_waterfall']['our_intra_block_value_usd']:.6g}"
             if r["gap_waterfall"].get("available") else "n/a"),
         f"- 可比分母（2腿·非hook·腿池全在watchlist = 类4+5+6）: {r['gap_waterfall'].get('comparable_denominator')}；类4单独（匹配到我方块末 episode）: {r['gap_waterfall'].get('matched_to_our_block_end_episodes')}" if r["gap_waterfall"].get("available") else "- 可比分母: n/a",
         f"- 集中度（全部确认 / hooked 确认）: {r['gap_waterfall'].get('concentration_all_confirmed')} / {r['gap_waterfall'].get('concentration_hooked_confirmed')}" if r["gap_waterfall"].get("available") else "- 集中度: n/a",
         f"- 单列、不计入确认合计: {r['gap_waterfall'].get('listed_separately_not_in_totals')}" if r["gap_waterfall"].get("available") else "- 单列: n/a",
         f"- 簇级 对手实际毛利(CONFIRMED) vs 簇价值: {({k: v for k, v in r['cluster_actual_vs_theoretical'].items() if k != 'rows'}) if r['cluster_actual_vs_theoretical'].get('available') else 'n/a'}",
         "", "## pair 级（非独立，次要）", o["conclusion"],
         f"- [次要诊断 any_positive_in_block] {r['any_positive_in_block']['metrics']['conclusion']}",
         f"- 因池未通过 gate 逐池验证排除: {r['episodes_excluded_state_unverified']} / {r['episodes_total']}，按原因 {r['episodes_excluded_by_reason']}；"
         f"hook_unmodeled 剔除单列: {r['hook_unmodeled_excluded']['n_episodes']} 个",
         *(["- **警告：未提供 --shards-dir，日志无法联结 topic，Mint/Burn/Fee 等日志可能把 episode 假关闭；"
            "episode 时长/≤1块占比/对手匹配结论不可靠，仅供调试。**"] if "SHARDS_NOT_GIVEN" in r["report_flags"] else []),
         *(["- **警告：VENUE_UNHEALTHY——至少一个 venue 的 gate 通过率 <0.99（仅健康指标，排除按 episode 逐池进行）。**"]
           if "VENUE_UNHEALTHY" in r["report_flags"] else []),
         f"- 报告标记: {r['report_flags']}；shards 覆盖缺口: {r['shards_coverage']['gaps']}；日志联结失败 {r['shards_coverage']['join_misses']}；非触及日志(Mint/Burn/Fee 等)忽略 {r['shards_coverage']['ignored_non_touch_lines']}；decisions 缺 block 字段行 {r['schema_missing_block_lines']}",
         f"- 被排除组（STATE_UNVERIFIED，仅供参考，不入总判）: {r['excluded_unverified_metrics']['conclusion']}",
         f"- tick 跨度: 检查 {r['tick_span']['episodes_checked']} 个；TICKS_BEYOND_SAMPLE {r['tick_span']['ticks_beyond_sample']['count']} 个"
         f"（占比 {_f(r['tick_span']['ticks_beyond_sample']['share'])}，峰值净利合计 {r['tick_span']['ticks_beyond_sample']['peak_net_usd_sum']:.6g} USD）；"
         f"TICK_SPAN_UNKNOWN {r['tick_span']['tick_span_unknown']['count']} 个（合计 {r['tick_span']['tick_span_unknown']['peak_net_usd_sum']:.6g} USD）；"
         f"单腿跨 word 数 p50={_f(r['tick_span']['words_crossed_legs']['p50'])} p90={_f(r['tick_span']['words_crossed_legs']['p90'])} max={_f(r['tick_span']['words_crossed_legs']['max'])}（均不计入总判）",
         "", "## 分组（venue 组合）"]
    for k, v in r["by_venue_combo"].items():
        L.append(f"- {k}: {v['conclusion']}")
    L += ["", "## 分组（hook_unmodeled）"]
    for k, v in r["by_hook_unmodeled"].items():
        L.append(f"- {k}: {v['conclusion']}")
    L += ["", "## 过滤器漏斗（独立边际，非累加）", fu["note"]]
    for g, v in fu["gates"].items():
        L.append(f"- {g}: 挡住 {v['blocked_episodes']} 个，净利>0 {v['blocked_positive_episodes']} 个合计 "
                 f"{v['blocked_positive_net_usd']:.6g} USD；仅此一门 {v['only_this_gate_episodes']} 个 "
                 f"{v['only_this_gate_net_usd']:.6g} USD；并集口径挡住 {v['union_blocked_episodes']} 个，净利>0 "
                 f"{v['union_blocked_positive_episodes']} 个合计 {v['union_blocked_positive_net_usd']:.6g} USD")
    for g, v in fu["signal_level"].items():
        sh = v["unpriced_share"]
        L.append(f"- [信号级] {g}: 被挡信号 {v['blocked_signals']}，有估值 {v['priced_signals']}"
                 f"（净利>0 {v['priced_positive_signals']} 个合计 {v['priced_positive_net_usd']:.6g} USD），"
                 f"无可用估值 {v['unpriced_signals']}（占比 {('%.1f%%' % (sh * 100)) if sh is not None else 'n/a'}）按 ra_window_cause: {v['unpriced_by_cause']}")
    L += [f"- 现网会下单(order): {fu['would_order_episodes']} 个，合计 {fu['would_order_net_usd']:.6g} USD",
          f"- 无任何门控阻挡: {fu['no_blocking_gate_episodes']} 个；record_all_capped: {fu['record_all_capped_episodes']} 个",
          "", "## 对手归因"]
    L.append(a["conclusion"] if a.get("available") else "未提供归因输出。")
    if a.get("available"):
        L.append(f"- 块内 tx_index 分布: {a['tx_index_distribution']}")
        L.append(f"- same_block_later_tx（开启块内 tx_index 更大的对手，未匹配）episode 数: {a['same_block_later_tx_episodes']}；"
                 f"归因覆盖: {a['coverage']}；标记: {a['flags']}")
        for t in a["top10_incumbent_to"]:
            L.append(f"- to={t['to']} 次数={t['count']}")
    L += ["", "## 覆盖缺口",
          f"- unknown_pool 日志 {c['unknown_pool_lines']} / {c['log_lines']} ({_f(c['unknown_pool_ratio'])})",
          f"- window_missing 日志 {c['window_missing_lines']}；ok:false 原因计数 {c['estimate_not_ok_reason_counts']}",
          "", "### 口径声明"] + [f"- {c}" for c in r["caveats"]] + ["", "### window_missing 归因（estimate 非 ok 的信号）"]
    for k, v in c["window_missing_attribution"]["rows"].items():
        L.append(f"- {k}: {v['count']}（{v['label']}）")
    L += [f"- 其他 ok:false 原因（非窗口）: {c['window_missing_attribution']['other_not_ok']}",
          "", "### unknown_pool 分类（按 registry）"]
    ub = c["unknown_pool_breakdown"]
    L.append(f"- 无 pool 字段的 unknown_pool 日志: {ub['lines_without_pool_field']}；registry: {'已提供' if ub['registry_given'] else '未提供'}")
    for k, v in ub["classes"].items():
        L.append(f"- {k}: 日志 {v['logs']}，不同池 {v['distinct_pools']}")
    for t in ub.get("top20_registry_factories", []):
        L.append(f"- factory {t['factory']}: 日志 {t['logs']}，不同池 {t['distinct_pools']}")
    L += [f"- skip_reason 计数 {c['skip_reason_counts']}", "", r["no_extrapolation"]]
    oq = r.get("onchain_quotes")
    if oq:
        L += ["", "## 链上精确报价（旁路）", oq["conclusion"], f"- {oq['caveat']}",
              "- 覆盖率口径：成功报价分子含 assumed 行，排除 pre-signal；assumed 行另列，不计入已验证净利/流量/存量。"]
        for k, v in oq["by_category"].items():
            cv = v["clusters"]
            L.append(f"- {k}: 被报价 {v['quoted']}，合格(去重) {v['eligible_unique']}，覆盖率 {_f(v['coverage'])}；毛利>0 {v['positive_gross']}，净利>0 {v['positive_net']}；"
                     f"簇 {cv['clusters']} 个，合计 {cv['value_sum_usd']:.6g} / p50 {_f(cv['p50_usd'])} / p90 {_f(cv['p90_usd'])} USD（理论值）；"
                     f"下一块仍为正占比 {_f(v['next_block_still_positive_share'])}（已知 {v['next_block_known']}）")
        sf = oq["stock_flow"]
        if sf["available"]:
            for nm in ("flow", "stock"):
                x = sf[nm]
                L.append(f"- {x['label']}: {x['items']} 项，合计 {x['value_sum_usd']:.6g} USD，p50 {_f(x['p50_usd'])} p90 {_f(x['p90_usd'])}；"
                         f"top1 占比 {_f(x['top1_share'])} top3 占比 {_f(x['top3_share'])}；top10 池 {x['top10_pools']}")
            sk = sf["stock"]
            nt, bs = sk["stock_only_because_no_touching_log"], sk["stock_by_span"]
            L.append(f"- 存量构成：仅因 shards 无触及日志 {nt['pools']} 池 / {nt['value_usd']:.6g} USD；因同版本持续>= {sf['static_min_blocks']} 块 {bs['pools']} 池 / {bs['value_usd']:.6g} USD")
            for t in sk["top_pools_named"]:
                L.append(f"  - 存量池 {t['pool']}: {t['value_usd']:.6g} USD，版本数 {t['versions']}，判定原因 {t['deciding_reason']}，报价行 {t['quote_rows']}")
            L.append(f"- 存量判定：deciding 池 = {sf['deciding_pool_rule']}；同版本持续 >= {sf['static_min_blocks']} 块或窗口内无触及日志；"
                     f"正利润行 {sf['positive_quote_rows']}，shards 未覆盖 {sf['uncovered_by_shards_rows']}")
        else:
            L.append(f"- 存量/流量: 不可用 {sf['reason']}")
        if oq.get("malformed_rows", {}).get("total"):
            L.append(f"- **警告 ONCHAIN_ROWS_MALFORMED**: 缺 head/net_usd/池字段计数 {oq['malformed_rows']}（未计入任何金额）")
        if "SHARDS_MISSING" in oq.get("flags", []):
            L.append("- **警告 SHARDS_MISSING**: 未提供 shards，无法区分存量/流量")
        if oq.get("pre_signal_state", {}).get("rows"):
            ps = oq["pre_signal_state"]
            L.append(f"- **警告 ONCHAIN_PRE_SIGNAL_ROWS**: {ps['rows']} 行 head < block，参考净利 {ps['reference_net_usd']:.6g} USD；已排除所有金额")
        af = oq.get("assumed_fee", {})
        if af.get("rows") or af.get("assumed_field_missing_rows"):
            L.append(f"- assumed 费率独立桶：{af.get('rows', 0)} 条，正净利 {af.get('positive_net', 0)} 条，流量 {af.get('flow_value_usd', 0):.6g} USD、存量 {af.get('stock_value_usd', 0):.6g} USD；旧行缺字段按 ASSUMED_FIELD_MISSING 隔离 {af.get('assumed_field_missing_rows', 0)} 条。")
            L.append(f"  - 无法推导并记 UNKNOWN 的 breakdown 行数：{af.get('breakdown_unknown_rows')}")
            L.append(f"  - assumed breakdown：{af.get('breakdown')}；净利 top20：{af.get('top20')}")
        hk = oq["hook_revert"]
        L.append(f"- HOOKED 按状态: {oq['by_category'].get('HOOKED', {}).get('status_counts')}；成功报价的 hooked 对 {hk['hooked_pairs_quoted_ok']}，"
                 f"HOOK_REVERT 行 {hk['hook_revert_rows']}（对 {hk['hook_revert_pairs']}）。{hk['label']}")
        for t in hk["top20"]:
            L.append(f"  - hook {t['hook_address']} {t['hook_selector']} 内部原因 {t['inner_reason_selector']}: {t['rows']}")
        cc = oq["control_consistency"]
        L.append(f"- 对照一致性: n={cc['n_compared']}{' DEGENERATE' if cc['degenerate'] else ''}，符号一致率 {_f(cc['sign_agreement'])}（阈值 {cc['threshold']}），"
                 f"相对差 p50 {_f(cc['rel_diff_p50'])} p90 {_f(cc['rel_diff_p90'])}；标记 {oq['flags']}")
    L += chainwide.render_md(r["chainwide_realized"])
    L += reconcile.render_md(r["reconciliation"])
    tq = r.get("tri_quotes")
    if tq:
        L += ["", "## 三角环路（链上精确报价）", tq["conclusion"], f"- {tq['caveat']}",
              "- 覆盖率口径：成功报价分子含 assumed 行，排除 pre-signal；assumed 行另列，不计入已验证净利/流量/存量。",
              f"- 状态计数: {tq['status_counts']}"]
        st = tq.get("stats") or {}
        if st:
            L.append(f"- 覆盖率: trigger={st.get('triggers_total')} enumerated={st.get('cycles_enumerated')} eligible={st.get('enumerated_eligible')} quoted={st.get('quoted_total')} coverage_cycles={st.get('coverage_cycles')}；丢弃占比(STALE/SUPERSEDED/THROTTLED/HEAD_BEHIND_SIGNAL)={st.get('drop_share_of_enumerated')}；逐分钟={st.get('status_minute_series')}")
            L.append(f"- 费率行计数: verified={st.get('quoted_total', 0) - st.get('v2_fee_inferred_rows', 0) - st.get('v2_fee_assumed_rows', 0)} inferred={st.get('v2_fee_inferred_rows', 0)} assumed={st.get('v2_fee_assumed_rows', 0)}")
            L.append(f"- rps需求估算（ESTIMATE，按实测 calls_per_cycle 外推）: {st.get('estimated_rps_for_coverage')}")
            L.append(f"- 字节码 SHA-256: {st.get('bytecode_sha256')}")
        sf = tq["stock_flow"]
        ps = tq.get("pre_signal_state", {})
        if ps.get("rows"):
            L.append(f"- **警告 ONCHAIN_PRE_SIGNAL_ROWS**: {ps['rows']} 行 head < trigger_block，参考净利 {ps['reference_net_usd']:.6g} USD；已排除所有金额")
        af = tq.get("assumed_fee", {})
        inf = tq.get("inferred_fee", {})
        if inf.get("rows"):
            L.append(f"- 推断费率 inferred_fee（独立于 verified/assumed）: {inf['rows']} 环，正利润 {inf['positive_profit_rows']}，正净利 {inf['positive_net_usd']:.6g} USD；证据等级为推算")
        if af.get("rows"):
            L.append(f"- 假设费率 assumed_fee（不进入已验证金额/头条）: {af['rows']} 环，正利润 {af['positive_profit_rows']}；"
                     f"flow {af['flow_value_usd']:.6g} USD，stock {af['stock_value_usd']:.6g} USD")
            L.append(f"  - assumed 独立 breakdown（不并入验证桶）: {af.get('breakdown')}")
            for cyc in af["top20_cycles"]:
                L.append(f"  - {cyc['net_usd']:.6g} USD: {cyc['pools']} tokens={cyc['tokens']} head={cyc['head']}")
        if sf["available"]:
            for nm in ("flow", "stock"):
                x = sf[nm]
                L.append(f"- {x['label']}: {x['items']} 项，合计 {x['value_sum_usd']:.6g} USD，p50 {_f(x['p50_usd'])} p90 {_f(x['p90_usd'])}；"
                         f"top1 占比 {_f(x['top1_share'])} top3 占比 {_f(x['top3_share'])}；top10 池 {x['top10_pools']}")
            L.append(f"- 存量判定：deciding 池 = {sf['deciding_pool_rule']}；同版本持续 >= {sf['static_min_blocks']} 块或窗口内无触及日志；"
                     f"正利润行 {sf['positive_quote_rows']}，shards 未覆盖 {sf['uncovered_by_shards_rows']}")
            if sf["stock"].get("top_pools_named"):
                L.append(f"- 存量池 Top10（同池跨版本合并）: {sf['stock']['top_pools_named']}")
        else:
            L.append(f"- 存量/流量: 不可用 {sf['reason']}")
        bd = tq["breakdown"]
        L += [f"- 拆分口径 {bd['basis']}；按 hooked 腿数: {bd['by_hooked_legs']}", f"- 按 venue 组合: {bd['by_venue_combo']}",
              f"- 中间币 Top10（{bd['middle_tokens_note']}）: {bd['middle_tokens_top10']}"]
        inc = tq["incumbent_three_plus_leg"]
        L.append(f"- 并列：对手 3 腿及以上已实现 {inc}（不得与上面相加）" if inc else "- 并列：对手 3 腿数据不可用（未给 attribution/txmeta）")
        hk = tq["hook_revert"]
        L.append(f"- HOOK_REVERT 行 {hk['rows']}，按 hook 地址 Top10 {hk['top10_hook_address']}。{hk['label']}")
        if hk.get("assumed_fee", {}).get("rows"):
            L.append(f"  - assumed HOOK_REVERT 独立桶: {hk['assumed_fee']}")
    return "\n".join(L) + "\n"


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Census report from engine record-all decisions")
    p.add_argument("--decisions", type=Path, required=True)
    p.add_argument("--gate-result", type=Path, default=None)
    p.add_argument("--attribution", type=Path, default=None)
    p.add_argument("--txmeta", type=Path, default=None)
    p.add_argument("--engine-metrics", type=Path, default=None, help="engine metrics.json (args -> --census-eager-hooked provenance)")
    p.add_argument("--pool-whitelist", type=Path, default=None, help="live pool whitelist JSON (list, or dict with lists/keys)")
    p.add_argument("--exclude-pools", type=Path, default=None, help="known-bad pools JSON (list or {pools, reasons})")
    p.add_argument("--prior-gate-pools", type=Path, action="append", default=[], help="earlier gate_pools.jsonl.gz (repeatable)")
    p.add_argument("--eth-usd", type=float, default=None, help="ETH/USD for the incumbent gas cost in the gap waterfall")
    p.add_argument("--decimals", type=Path, default=None, help="token decimals JSON (reconciliation dust floor)")
    p.add_argument("--token-prices", type=Path, default=None, help="token prices JSON {token: usd} (reconciliation dust floor)")
    p.add_argument("--old-rel-tol", type=float, default=0.01, help="reconciliation: OLD magnitude relative tolerance")
    p.add_argument("--old-dust-usd", type=float, default=1.0, help="reconciliation: OLD dust floor in USD")
    p.add_argument("--sink-min-repeats", type=int, default=3, help="reconciliation: sink evidence repeats")
    p.add_argument("--bucket-seconds", type=float, default=3600.0, help="time-series bucket (default hourly)")
    p.add_argument("--gate-pools", type=Path, default=None, help="gate_pools.jsonl.gz (default: next to --gate-result)")
    p.add_argument("--shards-dir", type=Path, default=None, help="window log shards (join to topic0, coverage check)")
    p.add_argument("--watchlist", type=Path, default=None, help="census watchlist json {pools:{key:{usd_volume}}}")
    p.add_argument("--live-min-pool-usd-volume", type=float, default=1000.0)
    p.add_argument("--registry", type=Path, default=None, help="pool_registry.json for unknown_pool classification")
    p.add_argument("--final-state", type=Path, default=None, help="for pool venue/factory lookup")
    p.add_argument("--onchain-quotes", type=Path, default=None, help="onchain_quotes.jsonl.gz from tools.chain_census.onchain_quoter")
    p.add_argument("--onchain-stats", type=Path, default=None, help="onchain_quoter_stats.json (default: next to --onchain-quotes)")
    p.add_argument("--tri-quotes", type=Path, default=None, help="tri_quotes.jsonl.gz from tools.chain_census.tri_scanner")
    p.add_argument("--tri-stats", type=Path, default=None, help="tri_stats.json (default: next to --tri-quotes)")
    p.add_argument("--static-min-blocks", type=int, default=600,
                   help="deciding pool unchanged this many blocks while positive => STATIC_INVENTORY (stock, not flow)")
    p.add_argument("--out-json", type=Path, required=True)
    p.add_argument("--out-md", type=Path, required=True)
    return p.parse_args(argv)


def main(argv=None) -> int:
    a = parse_args(argv)
    gate = json.load(open(a.gate_result)) if a.gate_result and Path(a.gate_result).exists() else None
    attr = json.load(open(a.attribution)) if a.attribution and Path(a.attribution).exists() else None
    gp = a.gate_pools or ((Path(gate["pool_verdicts_file"]) if gate and gate.get("pool_verdicts_file") else None)
                          or (a.gate_result.parent / "gate_pools.jsonl.gz" if a.gate_result else None))
    rep = build_report(a.decisions, gate, attr, venue_info_from_final_state(a.final_state),
                       metrics_path=a.engine_metrics,
                       whitelist=load_whitelist(a.pool_whitelist), registry_path=a.registry,
                       watchlist=load_watchlist_volumes(a.watchlist), live_min_pool_usd_volume=a.live_min_pool_usd_volume,
                       pool_verdicts=load_pool_verdicts(gp), shards_dir=a.shards_dir,
                       exclude_pools=load_exclude_pools(a.exclude_pools, a.prior_gate_pools), bucket_seconds=a.bucket_seconds,
                       txmeta=(load_txmeta(a.txmeta) if a.txmeta else None), eth_usd=a.eth_usd,
                       onchain_quotes=a.onchain_quotes, onchain_stats=a.onchain_stats, static_min_blocks=a.static_min_blocks,
                       recon_cfg=dict(decimals=load_decimals(a.decimals), prices=load_prices(a.token_prices, a.eth_usd),
                                      old_rel=a.old_rel_tol, old_dust_usd=a.old_dust_usd, min_repeats=a.sink_min_repeats),
                       tri_quotes=a.tri_quotes, tri_stats=a.tri_stats)
    rep["inputs_sha256"] = {str(p): sha256_file(p) for p in
                            (a.decisions, a.gate_result, gp, a.attribution, a.txmeta, a.final_state, a.engine_metrics, a.pool_whitelist, a.registry, a.watchlist, a.exclude_pools, *a.prior_gate_pools) if p}
    a.out_json.parent.mkdir(parents=True, exist_ok=True)
    with open(a.out_json, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in rep.items() if k != "_episodes"}, f, indent=2, ensure_ascii=False)
    with open(a.out_md, "w", encoding="utf-8") as f:
        f.write(render_md(rep))
    print(f"report written: {a.out_json} {a.out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
