#!/usr/bin/env python3
"""
tools/shadow/analyze_local_audit.py -- R20-LPAUDIT offline analysis script for local_audit.jsonl.

Reads local_audit.jsonl and produces precision, recall, latency, and gate threshold verdicts
stratified by pool type (V2, V3, V4, hooked, total), with zero RPC calls.

Threshold criteria from LOCAL_QUOTE_READINESS_20261001_CN.md:
  - G2: |delta_gross| p99 <= 3bps AND p99 <= $0.03
  - G3: Recall for onchain_net_usd >= $0.10: recall >= 95% AND Wilson 95% lower bound >= 90%
  - G6: Pass rate (local positive proportion) <= 8%
  - G7: Local latency p99 <= 5.0ms
  - Population rule: If a stratum has positive samples n < 30, verdict is INSUFFICIENT_SAMPLES.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.local_audit import DROP_CANDIDATE_REASON_PREFIXES, is_drop_candidate_reason  # noqa: E402


def compute_percentiles(values: Sequence[float], percentiles: Sequence[float]) -> Dict[float, float]:
    """Compute linear-interpolated percentiles matching numpy's default behavior."""
    if not values:
        return {p: 0.0 for p in percentiles}
    sorted_v = sorted(values)
    n = len(sorted_v)
    res: Dict[float, float] = {}
    for p in percentiles:
        if n == 1:
            res[p] = sorted_v[0]
            continue
        rank = (p / 100.0) * (n - 1)
        low = int(rank)
        high = min(low + 1, n - 1)
        weight = rank - low
        val = sorted_v[low] * (1.0 - weight) + sorted_v[high] * weight
        res[p] = val
    return res


def compute_wilson_lower_bound(k: int, n: int, confidence: float = 0.95) -> float:
    """Wilson score 95% confidence interval lower bound."""
    lower, _ = compute_wilson_interval(k, n, confidence=confidence)
    return lower


def compute_wilson_interval(k: int, n: int, confidence: float = 0.95) -> Tuple[float, float]:
    """R20-LPON: Wilson score confidence interval (lower, upper)."""
    if n <= 0:
        return 0.0, 0.0
    k = max(0, min(k, n))
    p_hat = k / n
    z = 1.959963984540054 if abs(confidence - 0.95) < 1e-4 else 1.96
    z2 = z * z
    denom = 1.0 + z2 / n
    center = p_hat + z2 / (2.0 * n)
    spread = z * math.sqrt((p_hat * (1.0 - p_hat) + z2 / (4.0 * n)) / n)
    lower = max(0.0, min(1.0, (center - spread) / denom))
    upper = max(0.0, min(1.0, (center + spread) / denom))
    if k == 0:
        lower = 0.0
    if k == n:
        upper = 1.0
    return lower, upper


POSITIVE_NET_USD = 0.10  # an on-chain net >= this counts as a "positive sample" for the recall gate
MIN_POSITIVE_SAMPLES = 30


def _num(v: Any) -> Optional[float]:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def local_margin_usd(row: Dict[str, Any], m_abs: float, m_bps: float) -> float:
    """Additive margin = max(m_abs, m_bps/1e4 * size_usd), with size_usd the row's
    USD notional (the audit row's `size_usd`: the LOCAL best size, falling back to
    the on-chain size) -- NOT the gross profit and NOT raw token units."""
    size_usd = _num(row.get("size_usd"))
    if size_usd is None:
        size_usd = _num(row.get("local_best_size_usd")) or _num(row.get("onchain_size_usd")) or 0.0
    return max(m_abs, (m_bps / 10000.0) * size_usd)


def local_decision(row: Dict[str, Any], m_abs: float, m_bps: float, min_net_profit_usd: float) -> Tuple[bool, str]:
    """(pass, kind). kind: 'positive' (local trusted, net >= threshold - margin),
    'negative' (local trusted, would drop), 'untrusted' (local_ok False -> PASS,
    per the design doc: an untrusted pool is never dropped), 'untrusted_no_net'
    (local ok but no net figure -> PASS)."""
    if not bool(row.get("local_ok")):
        return True, "untrusted"
    net = _num(row.get("local_best_net_usd"))
    if net is None:
        return True, "untrusted_no_net"
    thr = min_net_profit_usd - local_margin_usd(row, m_abs, m_bps)
    return (net >= thr), ("positive" if net >= thr else "negative")


def _pct(values: Sequence[float], p: float) -> Optional[float]:
    return compute_percentiles(values, [p])[p] if values else None


def _r(v: Optional[float], nd: int = 4) -> Optional[float]:
    return None if v is None else round(v, nd)


def parse_audit_file(
    file_path: Path,
    m_abs: float = 0.0,
    m_bps: float = 0.0,
    min_net_profit_usd: float = 0.0,
    total_signals: Optional[int] = None,
) -> Dict[str, Any]:
    """Reads local_audit.jsonl and computes stratified evaluation metrics.

    Denominators (per stratum, all explicit in the output): rows = every audit
    row (= every signal that was really quoted on-chain, ok or not);
    local_ok_rows; untrusted_rows; onchain_ok_rows. Pass rate = local passes /
    rows, with untrusted rows counted as PASS. Delta percentiles use only rows
    with a computed delta (local_ok AND onchain_ok AND the on-chain (dir,size)
    point available locally); latency percentiles use only local_ok rows.
    `total_signals` (optional, e.g. stats.signals_detected) is echoed so the
    audited fraction of all signals is visible -- the audit file itself only
    ever contains signals that reached the quote queue."""
    if not file_path.exists():
        raise FileNotFoundError(f"Audit file not found: {file_path}")

    records_by_stratum: Dict[str, List[Dict[str, Any]]] = {"ALL": [], "hooked": [], "ex_hook": []}
    total_lines = 0
    bad_lines = 0
    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                bad_lines += 1
                continue
            if not isinstance(rec, dict):
                bad_lines += 1
                continue
            total_lines += 1
            records_by_stratum["ALL"].append(rec)
            records_by_stratum["hooked" if rec.get("is_hooked") else "ex_hook"].append(rec)
            ptype = str(rec.get("pool_type") or "unknown").lower()
            records_by_stratum.setdefault(ptype, []).append(rec)

    strata_results: Dict[str, Any] = {}
    for stratum_name, recs in records_by_stratum.items():
        n_total = len(recs)
        delta_bps_vals: List[float] = []
        delta_usd_vals: List[float] = []
        latency_vals: List[float] = []
        local_ok_rows = untrusted_rows = onchain_ok_rows = 0
        local_pass_count = 0
        decision_counts: Dict[str, int] = {}
        local_reasons: Dict[str, int] = {}
        # R20-LQFIX: drop-candidate layer (reason-prefix keyed). Pass-rate / decision logic is untouched
        # (these rows still count as PASS there); this is an extra, separately visible layer.
        drop_cand_counts: Dict[str, int] = {}
        drop_cand_onchain_pos = 0
        pos_samples = pos_recalled = pos_recalled_by_local = 0
        pos_net_total = pos_net_recalled = 0.0

        for r in recs:
            loc_ok = bool(r.get("local_ok"))
            onc_ok = bool(r.get("onchain_ok"))
            local_ok_rows += loc_ok
            untrusted_rows += (not loc_ok)
            onchain_ok_rows += onc_ok
            reason = "OK" if loc_ok else str(r.get("local_reason") or "UNKNOWN")
            local_reasons[reason] = local_reasons.get(reason, 0) + 1
            row_drop_cand = (not loc_ok) and is_drop_candidate_reason(reason)
            if row_drop_cand:
                key = next(p for p in DROP_CANDIDATE_REASON_PREFIXES if reason.startswith(p))
                drop_cand_counts[key] = drop_cand_counts.get(key, 0) + 1

            if loc_ok:
                lat = _num(r.get("local_latency_ms"))
                if lat is not None:
                    latency_vals.append(lat)
            if loc_ok and onc_ok:
                dg_bps, dg_usd = _num(r.get("delta_gross_bps")), _num(r.get("delta_gross_usd"))
                if dg_bps is not None:
                    delta_bps_vals.append(dg_bps)
                if dg_usd is not None:
                    delta_usd_vals.append(dg_usd)

            passed, kind = local_decision(r, m_abs, m_bps, min_net_profit_usd)
            decision_counts[kind] = decision_counts.get(kind, 0) + 1
            local_pass_count += passed

            onchain_net = _num(r.get("onchain_net_usd"))
            if row_drop_cand and onc_ok and onchain_net is not None and onchain_net >= POSITIVE_NET_USD:
                drop_cand_onchain_pos += 1
            if onc_ok and onchain_net is not None and onchain_net >= POSITIVE_NET_USD:
                pos_samples += 1
                pos_net_total += onchain_net
                if passed:
                    pos_recalled += 1
                    pos_net_recalled += onchain_net
                    if kind == "positive":
                        pos_recalled_by_local += 1

        bps99 = _pct(delta_bps_vals, 99.0)
        usd99 = _pct(delta_usd_vals, 99.0)
        lat99 = _pct(latency_vals, 99.0)
        pass_rate = (local_pass_count / n_total) if n_total else None
        recall = (pos_recalled / pos_samples) if pos_samples else None
        wilson = compute_wilson_lower_bound(pos_recalled, pos_samples) if pos_samples else None

        g2 = None if bps99 is None or usd99 is None else (bps99 <= 3.0 and usd99 <= 0.03)
        g3 = None if not pos_samples else (recall >= 0.95 and wilson >= 0.90)
        g6 = None if pass_rate is None else (pass_rate <= 0.08)
        g7 = None if lat99 is None else (lat99 <= 5.0)
        if pos_samples < MIN_POSITIVE_SAMPLES:
            verdict = "INSUFFICIENT_SAMPLES"
        elif g2 is True and g3 is True and g6 is True and g7 is True:
            verdict = "PASS"
        else:  # a gate that could not be evaluated (None) is not a pass
            verdict = "FAIL"

        bps = compute_percentiles(delta_bps_vals, [50.0, 90.0, 99.0]) if delta_bps_vals else {}
        lat = compute_percentiles(latency_vals, [50.0, 99.0]) if latency_vals else {}
        # R20-LPON: on-mode metrics (pass rate, holdout false drop rate with Wilson interval)
        n_pass = sum(1 for r in recs if r.get("decision") in ("pass", "untrusted_pass"))
        n_holdout = sum(1 for r in recs if r.get("decision") == "holdout" or r.get("holdout") is True)
        n_drop_sampled = sum(1 for r in recs if r.get("decision") == "drop")
        drop_pcts = [float(r["drop_sample_pct"]) for r in recs if r.get("drop_sample_pct") is not None]
        eff_drop_pct = drop_pcts[0] if drop_pcts else 10.0
        est_total_drops = (n_drop_sampled / (eff_drop_pct / 100.0)) if eff_drop_pct > 0 else float(n_drop_sampled)
        est_total_signals = n_pass + n_holdout + est_total_drops
        on_pass_rate = (n_pass / est_total_signals) if est_total_signals > 0 else None

        holdout_recs = [r for r in recs if r.get("decision") == "holdout" or r.get("holdout") is True]
        n_holdout_total = len(holdout_recs)
        k_false_drop = sum(
            1 for r in holdout_recs
            if bool(r.get("onchain_ok")) and _num(r.get("onchain_net_usd")) is not None
            and _num(r.get("onchain_net_usd")) >= POSITIVE_NET_USD
        )
        false_drop_rate = (k_false_drop / n_holdout_total) if n_holdout_total > 0 else None
        fd_wilson_lower, fd_wilson_upper = compute_wilson_interval(k_false_drop, n_holdout_total) if n_holdout_total > 0 else (None, None)

        strata_results[stratum_name] = {
            "total_rows": n_total,
            "denominators": {
                "rows": n_total, "local_ok_rows": local_ok_rows, "untrusted_rows": untrusted_rows,
                "onchain_ok_rows": onchain_ok_rows, "delta_rows": len(delta_bps_vals),
                "latency_rows": len(latency_vals),
            },
            "local_reason_counts": dict(sorted(local_reasons.items(), key=lambda kv: -kv[1])),
            "decision_counts": decision_counts,
            "drop_candidate_counts": dict(sorted(drop_cand_counts.items())),
            "drop_candidate_rows": sum(drop_cand_counts.values()),
            "drop_candidate_onchain_positive_rows": drop_cand_onchain_pos,
            "pass_rate_if_drop_candidates_dropped": _r(
                (local_pass_count - sum(drop_cand_counts.values())) / n_total) if n_total else None,
            "delta_gross_sample_count": len(delta_bps_vals),
            "delta_gross_bps_p50": _r(bps.get(50.0)),
            "delta_gross_bps_p90": _r(bps.get(90.0)),
            "delta_gross_bps_p99": _r(bps99),
            "delta_gross_usd_p99": _r(usd99),
            "pos_samples_n": pos_samples,
            "pos_recalled_k": pos_recalled,
            "pos_recalled_by_local_trusted_k": pos_recalled_by_local,
            "recall": _r(recall),
            "value_weighted_recall": _r(pos_net_recalled / pos_net_total) if pos_net_total > 0 else None,
            "wilson_95_lower": _r(wilson),
            "pass_rate": _r(pass_rate),
            "local_pass_count": local_pass_count,
            "latency_ms_p50": _r(lat.get(50.0)),
            "latency_ms_p99": _r(lat99),
            "g2_delta_gross_pass": g2,
            "g3_recall_pass": g3,
            "g6_pass_rate_pass": g6,
            "g7_latency_pass": g7,
            "verdict": verdict,
            "on_mode": {
                "n_pass": n_pass,
                "n_holdout": n_holdout,
                "n_drop_sampled": n_drop_sampled,
                "est_total_drops": round(est_total_drops, 1),
                "est_total_signals": round(est_total_signals, 1),
                "pass_rate": _r(on_pass_rate),
                "holdout_samples_n": n_holdout_total,
                "holdout_false_drop_k": k_false_drop,
                "holdout_false_drop_rate": _r(false_drop_rate),
                "holdout_wilson_95_lower": _r(fd_wilson_lower),
                "holdout_wilson_95_upper": _r(fd_wilson_upper),
            },
        }

    is_on_mode = any("decision" in r for r in records_by_stratum.get("ALL", []))
    return {
        "total_lines": total_lines,
        "bad_lines": bad_lines,
        "total_signals": total_signals,
        "audited_fraction_of_signals": (total_lines / total_signals) if total_signals else None,
        "m_abs": m_abs,
        "m_bps": m_bps,
        "min_net_profit_usd": min_net_profit_usd,
        "positive_net_usd": POSITIVE_NET_USD,
        "reason_counts": strata_results["ALL"]["local_reason_counts"],
        "is_on_mode": is_on_mode,
        "strata": strata_results,
    }


def _fmt(v: Optional[float], spec: str) -> str:
    return "N/A" if v is None else format(v, spec)


def render_markdown_report(report_data: Dict[str, Any]) -> str:
    """Renders formatted markdown report from analysis data."""
    lines: List[str] = [
        "# 本地预筛校准分析报告 (Local Prescreen Audit Report)",
        "",
        f"- **审计行数 (= 实际送 eth_call 的信号)**: {report_data['total_lines']}"
        + (f" / 全部信号 {report_data['total_signals']} ({report_data['audited_fraction_of_signals'] * 100:.2f}%)"
           if report_data.get("total_signals") else ""),
        f"- **加性余量参数**: `m_abs` = ${report_data['m_abs']:.4f}, `m_bps` = {report_data['m_bps']:.2f} bps"
        " (margin = max(m_abs, m_bps/1e4 x size_usd))",
        f"- **净利判定阈值**: `min_net_profit_usd` = ${report_data['min_net_profit_usd']:.4f}；"
        "本地不可信(local_ok=false)一律按放行计",
        "",
        "## 1. 门槛判定标准 (Gate Thresholds)",
        "",
        "| 门槛 | 指标 | 要求 |",
        "|---|---|---|",
        "| **G2** | 毛利误差 \\|Δgross\\| (仅 local_ok 且链上 ok 且同 (dir,size) 点可得的行) | p99 ≤ 3.0 bps 且 p99 ≤ $0.03 |",
        "| **G3** | 链上净利 ≥ $0.10 召回率 | Recall ≥ 95.0%，Wilson 95% 下界 ≥ 90.0% |",
        "| **G6** | 放行率 (分母 = 全部审计行，不可信计放行) | Pass Rate ≤ 8.0% |",
        "| **G7** | 本地估算耗时 (仅 local_ok 行) | p99 ≤ 5.0 ms |",
        f"| **样本量** | 正样本不足规则 | 链上净利 ≥ $0.10 样本数 n < {MIN_POSITIVE_SAMPLES} 不下结论 (`INSUFFICIENT_SAMPLES`) |",
        "",
        "## 2. 各层统计与判定结果 (Stratified Results)",
        "",
        "| 分层 | 行数 | local_ok | 不可信 | 链上ok | Δ样本 | Δgross p50 (bps) | p99 (bps) | p99 ($) | 正样本 n | 召回率 | Wilson下界 | 放行率 | 耗时 p99 (ms) | 裁决 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    strata = report_data.get("strata", {})
    ordered_keys = ["ALL", "ex_hook", "hooked"] + sorted([k for k in strata if k not in ("ALL", "ex_hook", "hooked")])
    for key in ordered_keys:
        if key not in strata:
            continue
        s = strata[key]
        d = s["denominators"]
        n_pos = s["pos_samples_n"]
        recall_str = f"{s['recall'] * 100:.1f}% ({s['pos_recalled_k']}/{n_pos})" if n_pos else "N/A"
        wilson_str = f"{s['wilson_95_lower'] * 100:.1f}%" if n_pos else "N/A"
        pass_str = "N/A" if s["pass_rate"] is None else f"{s['pass_rate'] * 100:.2f}% ({s['local_pass_count']}/{d['rows']})"
        lines.append(
            f"| `{key}` | {d['rows']} | {d['local_ok_rows']} | {d['untrusted_rows']} | {d['onchain_ok_rows']} | "
            f"{d['delta_rows']} | {_fmt(s['delta_gross_bps_p50'], '.2f')} | {_fmt(s['delta_gross_bps_p99'], '.2f')} | "
            f"{_fmt(s['delta_gross_usd_p99'], '.4f')} | {n_pos} | {recall_str} | {wilson_str} | {pass_str} | "
            f"{_fmt(s['latency_ms_p99'], '.2f')} | **{s['verdict']}** |"
        )

    if report_data.get("is_on_mode"):
        lines.extend([
            "",
            "## 3. 在线预筛模式统计 (On-Mode Prescreen Analysis)",
            "",
            "| 分层 | pass 行数 | holdout 行数 | drop 抽样行 | 估计总信号 | 估计放行率 | holdout 样本 | 链上净利≥$0.10 (误滤) | 误滤率 | Wilson 95% 置信区间 |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ])
        for key in ordered_keys:
            if key not in strata:
                continue
            om = strata[key].get("on_mode", {})
            pr_str = f"{om['pass_rate'] * 100:.2f}%" if om.get("pass_rate") is not None else "N/A"
            fdr_str = f"{om['holdout_false_drop_rate'] * 100:.2f}%" if om.get("holdout_false_drop_rate") is not None else "N/A"
            w_str = f"[{om['holdout_wilson_95_lower'] * 100:.1f}%, {om['holdout_wilson_95_upper'] * 100:.1f}%]" if om.get("holdout_wilson_95_lower") is not None else "N/A"
            lines.append(
                f"| `{key}` | {om['n_pass']} | {om['n_holdout']} | {om['n_drop_sampled']} | "
                f"{om['est_total_signals']} | {pr_str} | {om['holdout_samples_n']} | "
                f"{om['holdout_false_drop_k']} | {fdr_str} | {w_str} |"
            )

    sec3 = "4" if report_data.get("is_on_mode") else "3"
    sec4 = "5" if report_data.get("is_on_mode") else "4"
    lines.extend([
        "",
        f"## {sec3}. 本地无法估算原因分布 (全部审计行为分母)",
        "",
        "| 原因码 | 出现次数 | 占比 |",
        "|---|---|---|",
    ])
    reasons = report_data.get("reason_counts", {})
    denom = report_data.get("total_lines", 0) or 1
    for rcode, cnt in sorted(reasons.items(), key=lambda x: x[1], reverse=True):
        lines.append(f"| `{rcode}` | {cnt} | {cnt / denom * 100:.2f}% |")

    lines.extend([
        "",
        f"## {sec4}. 丢弃候选层 (Drop candidates; R20-LQFIX)",
        "",
        "原因码前缀 " + " / ".join(f"`{p}`" for p in DROP_CANDIDATE_REASON_PREFIXES)
        + " 的行是“确定不可交易”的丢弃候选；G6 放行率口径不变 (它们仍计放行)，此处单列，并给出若丢弃后的放行率。",
        "",
        "| 分层 | 行数 | 丢弃候选行 | 明细 | 其中链上净利≥阈值 | 放行率(现口径) | 放行率(若丢弃候选) |",
        "|---|---|---|---|---|---|---|",
    ])
    for key in ordered_keys:
        if key not in strata:
            continue
        s = strata[key]
        detail = ", ".join(f"{k}={v}" for k, v in s.get("drop_candidate_counts", {}).items()) or "-"
        cur = "N/A" if s["pass_rate"] is None else f"{s['pass_rate'] * 100:.2f}%"
        alt_v = s.get("pass_rate_if_drop_candidates_dropped")
        alt = "N/A" if alt_v is None else f"{alt_v * 100:.2f}%"
        lines.append(
            f"| `{key}` | {s['denominators']['rows']} | {s.get('drop_candidate_rows', 0)} | {detail} | "
            f"{s.get('drop_candidate_onchain_positive_rows', 0)} | {cur} | {alt} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze local_audit.jsonl and evaluate readiness gates.")
    parser.add_argument("audit_file", type=Path, nargs="?", default=Path("local_audit.jsonl"),
                        help="Path to local_audit.jsonl (default: local_audit.jsonl)")
    parser.add_argument("--m-abs", type=float, default=0.0,
                        help="Additive margin absolute USD value (default: 0.0)")
    parser.add_argument("--m-bps", type=float, default=0.0,
                        help="Additive margin bps value (default: 0.0)")
    parser.add_argument("--min-net-profit-usd", type=float, default=0.0,
                        help="Baseline min net profit USD threshold (default: 0.0)")
    parser.add_argument("--total-signals", type=int, default=None,
                        help="Optional: stats.signals_detected of the session, to report the audited fraction")
    parser.add_argument("--out-md", type=Path, default=None,
                        help="Path to write Markdown analysis report")
    parser.add_argument("--out-json", type=Path, default=None,
                        help="Path to write JSON analysis results")

    args = parser.parse_args()

    try:
        report_data = parse_audit_file(
            file_path=args.audit_file,
            m_abs=args.m_abs,
            m_bps=args.m_bps,
            min_net_profit_usd=args.min_net_profit_usd,
            total_signals=args.total_signals,
        )
    except Exception as e:
        sys.stderr.write(f"Error parsing audit file {args.audit_file}: {e}\n")
        return 1

    md_content = render_markdown_report(report_data)

    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md_content, encoding="utf-8")
        print(f"[*] Markdown report written to {args.out_md}")

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(report_data, indent=2, sort_keys=True), encoding="utf-8")
        print(f"[*] JSON report written to {args.out_json}")

    print(md_content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
