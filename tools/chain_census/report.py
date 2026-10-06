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

from tools.chain_census.episodes import build_episodes, iter_decisions, parse_float  # noqa: E402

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
        "n_episodes": n, "degenerate": is_degenerate(n), "status_counts": dict(st),
        "n_closed": len(closed), "close_uncertain_episodes": sum(1 for e in eps if e.get("close_uncertain")), "duration_blocks_p50": d50, "duration_blocks_p90": d90,
        "closed_le1_block_ratio": le1,
        "peak_net_usd_p50": p50, "peak_net_usd_p90": p90, "peak_net_usd_sum": total,
    }
    tag = "DEGENERATE(n<20) " if out["degenerate"] else ""
    le1_s = f"{le1:.1%}" if le1 is not None else "n/a"
    out["conclusion"] = (
        f"{tag}共 {n} 个 episode（已关闭 {len(closed)}，右删失 {st.get('RIGHT_CENSORED', 0)}，"
        f"关闭未知 {st.get('UNKNOWN_CLOSE', 0)}；含无法判定块的 close_uncertain {out['close_uncertain_episodes']}）；持续块数 p50={_f(d50)} p90={_f(d90)}，"
        f"<=1 块关闭占比 {le1_s}；峰值净利 p50={_f(p50)} USD，p90={_f(p90)} USD，窗口内合计 {total:.6g} USD（理论峰值之和，未外推）。"
    )
    return out


def _f(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{x:.6g}"


_GATE_ZERO = {"blocked_episodes": 0, "blocked_positive_episodes": 0, "blocked_positive_net_usd": 0.0,
              "only_this_gate_episodes": 0, "only_this_gate_net_usd": 0.0,
              "union_blocked_episodes": 0, "union_blocked_positive_episodes": 0, "union_blocked_positive_net_usd": 0.0}


def funnel(eps: List[Dict[str, Any]]) -> Dict[str, Any]:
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


def _group_ok(gate: Dict[str, Any], venue: str, factory: str) -> bool:
    v = (gate.get("venues") or {}).get(venue)
    if not v or v.get("status") != "VERIFIED":
        return False
    bf = (v.get("by_factory") or {}).get(factory)
    return bool(bf) and bf.get("status") == "VERIFIED"


def gate_excludes(ep: Dict[str, Any], gate: Optional[Dict[str, Any]], venues: Dict[str, Tuple[str, str]]) -> bool:
    """True when the episode must be excluded because a pool's venue/factory is not verified.
    Fail-closed: no gate result, GATE_NOT_RUN, or a pool whose venue is unknown while any group is unverified."""
    if not gate or gate.get("status") in ("GATE_NOT_RUN", "REFUSED"):
        return True
    for pool in (ep["pool_cheap"], ep["pool_expensive"]):
        info = venues.get(pool)
        if info is None:
            all_ok = all(_group_ok(gate, v, f) for v, g in (gate.get("venues") or {}).items()
                         for f in (g.get("by_factory") or {}))
            if not all_ok:
                return True
            continue
        if not _group_ok(gate, info[0], info[1]):
            return True
    return False


def _combo(ep: Dict[str, Any], venues: Dict[str, Tuple[str, str]]) -> str:
    a = venues.get(ep["pool_cheap"], ("?", ""))[0]
    b = venues.get(ep["pool_expensive"], ("?", ""))[0]
    return f"{a}->{b}"


def attribution_section(eps: List[Dict[str, Any]], attr: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if attr is None:
        return {"available": False}
    by_id = {e.get("episode_id"): e for e in attr.get("episodes", [])}
    taken = [by_id[e["episode_id"]] for e in eps if by_id.get(e["episode_id"], {}).get("taken_by_incumbent")]
    lags = [t["lag_blocks"] for t in taken if t.get("lag_blocks") is not None]
    idxs = [t["tx_index"] for t in taken if t.get("tx_index") is not None]
    to_cnt = Counter(t.get("incumbent_to") for t in taken)
    profit_usd = sum(t["incumbent_gross_profit"]["usd"] for t in taken
                     if t.get("incumbent_gross_profit") and t["incumbent_gross_profit"].get("usd") is not None)
    null_usd = sum(1 for t in taken if not t.get("incumbent_gross_profit")
                   or t["incumbent_gross_profit"].get("usd") is None)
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
        "incumbent_gross_profit_usd_sum": profit_usd, "incumbent_gross_profit_usd_null_count": null_usd,
        "incumbent_gross_profit_raw_by_token": dict(raw_by_token),
        "top10_incumbent_to": [{"to": k, "count": v} for k, v in to_cnt.most_common(10)],
        "direction_unverified_matches": sum(1 for t in taken if t.get("direction_verified") is False),
    }
    tag = "DEGENERATE(n<20) " if out["degenerate"] else ""
    out["conclusion"] = (
        f"{tag}{len(eps)} 个 episode 中 {len(taken)} 个被对手吃掉；lag 块数 p50={_f(out['lag_blocks_p50'])} "
        f"p90={_f(out['lag_blocks_p90'])}，lag=1 占比 {('%.1f%%' % (lag1 * 100)) if lag1 is not None else 'n/a'}；"
        f"对手毛利 USD 合计 {profit_usd:.6g}（另 {null_usd} 笔因缺 decimals/价格为 null）。"
    )
    return out


def build_report(decisions: Path, gate: Optional[Dict[str, Any]], attr: Optional[Dict[str, Any]],
                 venues: Dict[str, Tuple[str, str]], warn=print) -> Dict[str, Any]:
    eps, cov = build_episodes(iter_decisions(decisions), warn=warn)
    included = [e for e in eps if not gate_excludes(e, gate, venues)]
    excluded = [e for e in eps if gate_excludes(e, gate, venues)]
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for e in included:
        groups[_combo(e, venues)].append(e)
    hook = {"hook_unmodeled": [e for e in included if e.get("hook_unmodeled")],
            "hook_modeled_or_none": [e for e in included if not e.get("hook_unmodeled")]}
    lines = cov["lines"]
    unknown_pool = cov["skip_reasons"].get("unknown_pool", 0)
    nblocks = (cov["to_block"] - cov["from_block"] + 1) if cov["from_block"] is not None else 0
    span = None
    if cov["first_recv_ns"] is not None and cov["last_recv_ns"] is not None:
        span = (cov["last_recv_ns"] - cov["first_recv_ns"]) / 1e9
    return {
        "from_block": cov["from_block"], "to_block": cov["to_block"], "blocks": nblocks,
        "window_seconds": span, "window_seconds_source": "recv_ns" if span is not None else None,
        "window_seconds_estimate_from_blocks": nblocks * SECONDS_PER_BLOCK_ESTIMATE,
        "gate_status": (gate or {}).get("status", "GATE_NOT_RUN"),
        "gate_flags": (gate or {}).get("flags", []),
        "episodes_total": len(eps), "episodes_excluded_state_unverified": len(excluded),
        "episodes_included": len(included),
        "overall": episode_metrics(included),
        "excluded_unverified_metrics": episode_metrics(excluded),
        "by_venue_combo": {k: episode_metrics(v) for k, v in sorted(groups.items())},
        "by_hook_unmodeled": {k: episode_metrics(v) for k, v in hook.items()},
        "funnel": funnel(included),
        "attribution": attribution_section(included, attr),
        "coverage": {
            "log_lines": lines, "unknown_pool_lines": unknown_pool,
            "unknown_pool_ratio": (unknown_pool / lines) if lines else None,
            "window_missing_lines": cov["skip_reasons"].get("window_missing", 0),
            "skip_reason_counts": cov["skip_reasons"],
            "estimate_not_ok_reason_counts": cov["estimate_not_ok_reasons"],
            "record_all_capped_episodes": sum(1 for e in eps if e.get("record_all_capped")),
        },
        "no_extrapolation": "金额仅为采集窗口内实际合计，未外推到 24 小时。",
        "state_gate_scope_note": "闸门比对 reserves / sqrtPriceX96 / tick / liquidity；tick 表未比对。",
        "_episodes": eps,
    }


def render_md(r: Dict[str, Any]) -> str:
    o, a, c, fu = r["overall"], r["attribution"], r["coverage"], r["funnel"]
    L = [f"# 链上套利机会普查报告",
         f"- 区间: {r['from_block']} .. {r['to_block']}（{r['blocks']} 块；时长 "
         f"{_f(r['window_seconds'])} 秒[{r['window_seconds_source']}]，按块估算 {_f(r['window_seconds_estimate_from_blocks'])} 秒 ESTIMATE）",
         f"- 状态闸门: {r['gate_status']} {r['gate_flags']}；{r['state_gate_scope_note']}",
         f"- 输入 sha256: {json.dumps(r.get('inputs_sha256', {}), ensure_ascii=False)}",
         "", "## 总判（已通过闸门的 episode）", o["conclusion"],
         f"- 因状态未验证排除: {r['episodes_excluded_state_unverified']} / {r['episodes_total']}",
         f"- 被排除组（STATE_UNVERIFIED，仅供参考，不入总判）: {r['excluded_unverified_metrics']['conclusion']}", "",
         "## 分组（venue 组合）"]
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
    L += [f"- 现网会下单(order): {fu['would_order_episodes']} 个，合计 {fu['would_order_net_usd']:.6g} USD",
          f"- 无任何门控阻挡: {fu['no_blocking_gate_episodes']} 个；record_all_capped: {fu['record_all_capped_episodes']} 个",
          "", "## 对手归因"]
    L.append(a["conclusion"] if a.get("available") else "未提供归因输出。")
    if a.get("available"):
        L.append(f"- 块内 tx_index 分布: {a['tx_index_distribution']}")
        for t in a["top10_incumbent_to"]:
            L.append(f"- to={t['to']} 次数={t['count']}")
    L += ["", "## 覆盖缺口",
          f"- unknown_pool 日志 {c['unknown_pool_lines']} / {c['log_lines']} ({_f(c['unknown_pool_ratio'])})",
          f"- window_missing 日志 {c['window_missing_lines']}；ok:false 原因计数 {c['estimate_not_ok_reason_counts']}",
          f"- skip_reason 计数 {c['skip_reason_counts']}", "", r["no_extrapolation"]]
    return "\n".join(L) + "\n"


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Census report from engine record-all decisions")
    p.add_argument("--decisions", type=Path, required=True)
    p.add_argument("--gate-result", type=Path, default=None)
    p.add_argument("--attribution", type=Path, default=None)
    p.add_argument("--txmeta", type=Path, default=None)
    p.add_argument("--final-state", type=Path, default=None, help="for pool venue/factory lookup")
    p.add_argument("--out-json", type=Path, required=True)
    p.add_argument("--out-md", type=Path, required=True)
    return p.parse_args(argv)


def main(argv=None) -> int:
    a = parse_args(argv)
    gate = json.load(open(a.gate_result)) if a.gate_result and Path(a.gate_result).exists() else None
    attr = json.load(open(a.attribution)) if a.attribution and Path(a.attribution).exists() else None
    rep = build_report(a.decisions, gate, attr, venue_info_from_final_state(a.final_state))
    rep["inputs_sha256"] = {str(p): sha256_file(p) for p in
                            (a.decisions, a.gate_result, a.attribution, a.txmeta, a.final_state) if p}
    a.out_json.parent.mkdir(parents=True, exist_ok=True)
    with open(a.out_json, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in rep.items() if k != "_episodes"}, f, indent=2, ensure_ascii=False)
    with open(a.out_md, "w", encoding="utf-8") as f:
        f.write(render_md(rep))
    print(f"report written: {a.out_json} {a.out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
