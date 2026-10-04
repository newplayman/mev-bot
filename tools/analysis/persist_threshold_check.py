#!/usr/bin/env python3
"""
tools/analysis/persist_threshold_check.py -- Pair Persistence Threshold Validator.

Analyzes the effectiveness of filtering opportunities using the pair persistence table's
`close_le1_frac` (historical fraction of episodes closed within <=1 block).
Evaluates:
  1. Per-order table matching real live orders against persistence table(s).
  2. Threshold sweep: max_close_le1_frac in [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.50, 1.0]
     x missing/insufficient mode in {"pass", "block"}.
  3. Dropped signals opportunity retention rate and distribution.
  4. Overall persistence table close_le1_frac distribution for sufficient pairs.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

DEFAULT_THRESHOLDS = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.50, 1.0]
DEFAULT_MODES = ["pass", "block"]


def canonical_pool_key(key: str) -> str:
    """Normalize pool address or V4 poolId: lowercase with 0x prefix."""
    k = (key or "").strip().lower()
    if not k:
        return ""
    return k if k.startswith("0x") else "0x" + k


def make_pair_key(pool_a: str, pool_b: str) -> str:
    """Create canonical unordered pool pair key: min(a,b):max(a,b)."""
    pa = canonical_pool_key(pool_a)
    pb = canonical_pool_key(pool_b)
    return f"{min(pa, pb)}:{max(pa, pb)}"


def lookup_pair(
    table: Dict[str, Any], pool_a: str, pool_b: str
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """
    Lookup unordered pool pair in table trying both ordering conventions:
      1. min(a,b):max(a,b)
      2. max(a,b):min(a,b)
    Returns (matched_key, metrics_dict) or (None, None).
    """
    pa = canonical_pool_key(pool_a)
    pb = canonical_pool_key(pool_b)
    if not pa or not pb:
        return None, None

    k1 = f"{min(pa, pb)}:{max(pa, pb)}"
    if k1 in table:
        return k1, table[k1]

    k2 = f"{max(pa, pb)}:{min(pa, pb)}"
    if k2 in table:
        return k2, table[k2]

    return None, None


def load_persistence_table(path: Union[str, Path]) -> Dict[str, Any]:
    """
    Load JSON persistence table. Supports raw dict, dict with 'pairs' key.
    """
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Persistence table not found: {p}")
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict) and "pairs" in data and isinstance(data["pairs"], dict):
        return data["pairs"]
    if isinstance(data, dict):
        return data
    raise ValueError(f"Invalid persistence table format in {path}: expected dict")


def detect_competitor_qb1(
    order_id: str,
    skip_record: Optional[Dict[str, Any]],
    window_dir: Path,
) -> Tuple[bool, str]:
    """
    Determine if an order was stolen by a competitor in block qb+1.
    Uses:
      1. forensics_tools/culprit_table.json if present (direct forensic attribution).
      2. ROOTCAUSE_CN.md / FORENSICS_CN.md if present.
      3. skips.jsonl: intervening_events (is_competitor & block == qb+1) or
         attribution == EATEN_BY_OTHER_ARB with event in qb+1.
    Returns (is_competitor_qb1, reason_string).
    """
    # 1. Check culprit_table.json in forensics_tools/
    culprit_file = window_dir / "forensics_tools" / "culprit_table.json"
    if culprit_file.is_file():
        try:
            with open(culprit_file, "r", encoding="utf-8") as f:
                culprit_data = json.load(f)
                for item in culprit_data:
                    if item.get("order") == order_id:
                        culprit = item.get("culprit") or {}
                        dblk = culprit.get("dblk_vs_qb")
                        actor = item.get("actor") or culprit.get("label") or "unknown"
                        if dblk == 1:
                            return True, f"culprit_table: dblk_vs_qb=1 ({actor})"
                        else:
                            return False, f"culprit_table: dblk_vs_qb={dblk} ({actor})"
        except Exception:
            pass

    # 2. Check ROOTCAUSE_CN.md in window_dir
    rc_file = window_dir / "ROOTCAUSE_CN.md"
    if rc_file.is_file():
        try:
            text = rc_file.read_text(encoding="utf-8")
            # Pattern matching: look for order_id substring
            sub_id = order_id.replace("lr-ENG_winv2-", "")
            for line in text.splitlines():
                if sub_id in line:
                    if "真机会被抢" in line or "真机会被对手" in line:
                        return True, "ROOTCAUSE_CN: 真机会被抢 (qb+1)"
                    elif "幽灵" in line:
                        return False, "ROOTCAUSE_CN: 幽灵单"
                    elif "推走" in line or "移走" in line:
                        return False, "ROOTCAUSE_CN: 不利流量推走"
        except Exception:
            pass

    # 3. Fallback to skip_record from skips.jsonl
    if skip_record:
        qb = skip_record.get("quote_block")
        events = skip_record.get("intervening_events") or []
        attr = skip_record.get("attribution") or "UNKNOWN"

        # Check explicit competitor flag in qb+1
        for ev in events:
            if ev.get("block") == (qb + 1 if qb is not None else None) and bool(ev.get("is_competitor")):
                return True, "skips.jsonl: intervening_event is_competitor=True at qb+1"

        # Check EATEN_BY_OTHER_ARB with qb+1 event
        if attr == "EATEN_BY_OTHER_ARB":
            if qb is not None and any(ev.get("block") == qb + 1 for ev in events):
                return True, "skips.jsonl: EATEN_BY_OTHER_ARB with event at qb+1"
            return True, "skips.jsonl: EATEN_BY_OTHER_ARB"

        return False, f"skips.jsonl: attribution={attr}"

    return False, "no_evidence"


def load_window_orders(
    window_dir: Union[str, Path],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], str]:
    """
    Extract orders and dropped signals from a window directory.
    Returns:
      (orders_list, dropped_signals_list, pool_source_note)
    """
    wdir = Path(window_dir)
    if not wdir.is_dir():
        raise NotADirectoryError(f"Window directory not found: {wdir}")

    # 1. Locate skips.jsonl
    skips_path = wdir / "skips" / "skips.jsonl"
    if not skips_path.is_file():
        skips_path = wdir / "skips.jsonl"

    skips_by_oid: Dict[str, Dict[str, Any]] = {}
    if skips_path.is_file():
        with open(skips_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        d = json.loads(line)
                        if "order_id" in d:
                            skips_by_oid[d["order_id"]] = d
                    except Exception:
                        pass

    # 2. Locate pool information from simulate.jsonl (primary) and others
    sim_path = wdir / "run" / "simulate.jsonl"
    pools_by_oid: Dict[str, Tuple[Optional[str], Optional[str], str]] = {}
    if sim_path.is_file():
        with open(sim_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        d = json.loads(line)
                        oid = d.get("order_id")
                        if oid and ("pool_cheap" in d or "pool_expensive" in d):
                            pools_by_oid[oid] = (
                                d.get("pool_cheap"),
                                d.get("pool_expensive"),
                                "run/simulate.jsonl (pool_cheap, pool_expensive)",
                            )
                    except Exception:
                        pass

    # Fallback to local2_verify.jsonl if needed
    l2_path = wdir / "run" / "local2_verify.jsonl"
    if l2_path.is_file():
        with open(l2_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        d = json.loads(line)
                        oid = d.get("order_id")
                        if oid and oid not in pools_by_oid:
                            pools_by_oid[oid] = (
                                d.get("pool_cheap"),
                                d.get("pool_expensive"),
                                "run/local2_verify.jsonl (pool_cheap, pool_expensive)",
                            )
                    except Exception:
                        pass

    # 3. Read runner_orders.jsonl to find all sent / settled orders
    ro_path = wdir / "run" / "runner_orders.jsonl"
    sent_oids: List[str] = []
    settled_results: Dict[str, str] = {}
    if ro_path.is_file():
        with open(ro_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        d = json.loads(line)
                        oid = d.get("order_id")
                        if not oid:
                            continue
                        outcome = d.get("outcome")
                        if outcome == "sent" and oid not in sent_oids:
                            sent_oids.append(oid)
                        if outcome == "settled" and "result" in d:
                            settled_results[oid] = str(d["result"])
                    except Exception:
                        pass

    # If no runner_orders, use order_ids from skips
    target_oids = sent_oids if sent_oids else list(skips_by_oid.keys())

    orders: List[Dict[str, Any]] = []
    source_notes = set()
    for oid in target_oids:
        sk = skips_by_oid.get(oid, {})
        pool_info = pools_by_oid.get(oid)
        if pool_info:
            pc, pe, src = pool_info
            source_notes.add(src)
        else:
            pc, pe = None, None
            src = "MISSING in simulate/local2_verify"
            source_notes.add(src)

        is_stolen, stolen_reason = detect_competitor_qb1(oid, sk, wdir)
        settled = settled_results.get(oid) or sk.get("settled_result") or "unknown"
        attr = sk.get("attribution") or "UNKNOWN"

        orders.append({
            "window": wdir.name,
            "order_id": oid,
            "pool_cheap": pc,
            "pool_expensive": pe,
            "pool_source": src,
            "settled_result": settled,
            "skips_attribution": attr,
            "is_competitor_qb1": is_stolen,
            "stolen_reason": stolen_reason,
        })

    # 4. Load dropped_signals.jsonl
    dropped_path = wdir / "run" / "dropped_signals.jsonl"
    dropped_signals: List[Dict[str, Any]] = []
    if dropped_path.is_file():
        with open(dropped_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        d = json.loads(line)
                        if "pool_cheap" in d and "pool_expensive" in d:
                            dropped_signals.append({
                                "window": wdir.name,
                                "block_number": d.get("block_number"),
                                "pool_cheap": d.get("pool_cheap"),
                                "pool_expensive": d.get("pool_expensive"),
                                "gap_bps": d.get("gap_bps"),
                                "excess_bps": d.get("excess_bps"),
                            })
                    except Exception:
                        pass

    pool_source_summary = "; ".join(sorted(source_notes)) if source_notes else "None"
    return orders, dropped_signals, pool_source_summary


def compute_distribution(values: Sequence[float]) -> Dict[str, Any]:
    """Compute distribution percentiles and statistics for a float sequence."""
    if not values:
        return {
            "count": 0,
            "min": None,
            "p10": None,
            "p25": None,
            "p50": None,
            "p75": None,
            "p90": None,
            "max": None,
            "mean": None,
        }
    s = sorted(values)
    n = len(s)

    def _pct(p: float) -> float:
        k = max(1, math.ceil(p / 100.0 * n))
        return s[min(k, n) - 1]

    return {
        "count": n,
        "min": round(s[0], 6),
        "p10": round(_pct(10.0), 6),
        "p25": round(_pct(25.0), 6),
        "p50": round(float(statistics.median(s)), 6),
        "p75": round(_pct(75.0), 6),
        "p90": round(_pct(90.0), 6),
        "max": round(s[-1], 6),
        "mean": round(float(statistics.mean(s)), 6),
    }


def analyze_threshold_sweep(
    orders: Sequence[Dict[str, Any]],
    table: Dict[str, Any],
    thresholds: Sequence[float] = DEFAULT_THRESHOLDS,
    modes: Sequence[str] = DEFAULT_MODES,
) -> List[Dict[str, Any]]:
    """
    Run threshold sweep on orders against a persistence table.
    Rule:
      - If pair unhit or insufficient:
          mode == 'block' -> blocked
          mode == 'pass'  -> not blocked (passed)
      - If pair hit and sufficient:
          close_le1_frac > threshold -> blocked
          close_le1_frac <= threshold -> passed (boundary equality keeps/passes)
    """
    total_orders = len(orders)
    total_stolen = sum(1 for o in orders if o.get("is_competitor_qb1"))
    total_other = total_orders - total_stolen

    sweep_results: List[Dict[str, Any]] = []

    for mode in modes:
        for th in thresholds:
            blocked_orders: List[Dict[str, Any]] = []
            for o in orders:
                pc = o.get("pool_cheap")
                pe = o.get("pool_expensive")
                if not pc or not pe:
                    is_blocked = (mode == "block")
                else:
                    _, stats = lookup_pair(table, pc, pe)
                    if stats is None or stats.get("insufficient", False):
                        is_blocked = (mode == "block")
                    else:
                        frac = stats.get("close_le1_frac")
                        if frac is None:
                            is_blocked = (mode == "block")
                        else:
                            is_blocked = (frac > th)

                if is_blocked:
                    blocked_orders.append(o)

            b_total = len(blocked_orders)
            b_stolen = sum(1 for o in blocked_orders if o.get("is_competitor_qb1"))
            b_other = b_total - b_stolen
            passed_total = total_orders - b_total

            stolen_block_rate = (b_stolen / total_stolen) if total_stolen > 0 else 0.0
            other_block_rate = (b_other / total_other) if total_other > 0 else 0.0

            sweep_results.append({
                "threshold": th,
                "mode": mode,
                "total_orders": total_orders,
                "blocked_total": b_total,
                "blocked_stolen": b_stolen,
                "blocked_other": b_other,
                "passed_total": passed_total,
                "stolen_block_rate": round(stolen_block_rate, 4),
                "other_block_rate": round(other_block_rate, 4),
                "total_stolen": total_stolen,
                "total_other": total_other,
            })

    return sweep_results


def analyze_dropped_signals(
    signals: Sequence[Dict[str, Any]],
    table: Dict[str, Any],
    thresholds: Sequence[float] = DEFAULT_THRESHOLDS,
    modes: Sequence[str] = DEFAULT_MODES,
) -> Dict[str, Any]:
    """
    Analyze persistence metrics and retention rate for dropped_signals.
    """
    total = len(signals)
    if total == 0:
        return {"total": 0, "hits": 0, "hit_rate": 0.0, "distribution": None, "retention": []}

    hits = 0
    suff_count = 0
    close_le1_vals: List[float] = []

    annotated = []
    for s in signals:
        pc = s.get("pool_cheap")
        pe = s.get("pool_expensive")
        pair_key, stats = lookup_pair(table, pc, pe)
        hit = (stats is not None)
        if hit:
            hits += 1
            if not stats.get("insufficient", False):
                suff_count += 1
            val = stats.get("close_le1_frac")
            if val is not None:
                close_le1_vals.append(val)
        annotated.append({"hit": hit, "stats": stats})

    dist = compute_distribution(close_le1_vals)

    retention: List[Dict[str, Any]] = []
    for mode in modes:
        for th in thresholds:
            passed = 0
            for item in annotated:
                hit = item["hit"]
                stats = item["stats"]
                if not hit or stats.get("insufficient", False):
                    is_passed = (mode == "pass")
                else:
                    frac = stats.get("close_le1_frac")
                    is_passed = (frac is not None and frac <= th)
                if is_passed:
                    passed += 1

            retention_rate = passed / total
            retention.append({
                "threshold": th,
                "mode": mode,
                "passed": passed,
                "total": total,
                "retention_rate": round(retention_rate, 4),
            })

    return {
        "total": total,
        "hits": hits,
        "hit_rate": round(hits / total, 4),
        "sufficient_count": suff_count,
        "sufficient_rate": round(suff_count / total, 4),
        "distribution": dist,
        "retention": retention,
    }


def analyze_table_distribution(
    table: Dict[str, Any],
    thresholds: Sequence[float] = DEFAULT_THRESHOLDS,
) -> Dict[str, Any]:
    """
    Analyze overall distribution of close_le1_frac across sufficient pairs in table.
    """
    suff_pairs = [v for v in table.values() if not v.get("insufficient", False)]
    suff_le1_vals = [
        v["close_le1_frac"]
        for v in suff_pairs
        if v.get("close_le1_frac") is not None
    ]

    dist = compute_distribution(suff_le1_vals)

    threshold_counts: List[Dict[str, Any]] = []
    n_suff = len(suff_le1_vals)
    for th in thresholds:
        cnt = sum(1 for x in suff_le1_vals if x <= th)
        pct = (cnt / n_suff) if n_suff > 0 else 0.0
        threshold_counts.append({
            "threshold": th,
            "count": cnt,
            "total_sufficient": n_suff,
            "pct": round(pct, 4),
        })

    return {
        "total_pairs": len(table),
        "sufficient_pairs": len(suff_pairs),
        "insufficient_pairs": len(table) - len(suff_pairs),
        "distribution": dist,
        "threshold_counts": threshold_counts,
    }


def generate_markdown_report(report_data: Dict[str, Any]) -> str:
    """Generate comprehensive GitHub-flavored Markdown report."""
    tables_meta = report_data["tables_meta"]
    orders = report_data["orders"]
    sweep_by_table = report_data["sweep_by_table"]
    dropped_by_table = report_data["dropped_by_table"]
    overall_by_table = report_data["overall_by_table"]
    pool_source_summary = report_data["pool_source_summary"]

    lines: List[str] = [
        "# 池对持续性阈值过滤离线分析报告",
        "## Pair Persistence Threshold Check Report",
        "",
        "## 1. 分析背景与数据来源",
        f"- **实盘订单两腿池字段来源**：`{pool_source_summary}`",
        f"- **分析窗口数**：{len(report_data['window_dirs'])}（包含：{', '.join(report_data['window_dirs'])}）",
        f"- **实盘单总数**：{len(orders)} 笔，其中被竞争对手在 qb+1 抢走：{sum(1 for o in orders if o.get('is_competitor_qb1'))} 笔，其他原因：{sum(1 for o in orders if not o.get('is_competitor_qb1'))} 笔",
        f"- **未发信号（dropped_signals）总数**：{report_data['total_dropped_signals']} 条",
        f"- **持续性表数**：{len(tables_meta)} 个",
        "",
    ]

    for tm in tables_meta:
        lines.append(f"  - 表 `{tm['name']}`：路径 `{tm['path']}`，共 {tm['total_pairs']} 池对（充足样本 {tm['sufficient_pairs']}）")
    lines.append("")

    # Section 2: Per-order table
    lines.extend([
        "## 2. 逐单明细表（Per-Order Analysis Table）",
        "",
    ])

    # Build header
    header = [
        "Window",
        "Order ID",
        "Pool Cheap",
        "Pool Expensive",
    ]
    for tm in tables_meta:
        tname = tm["name"]
        header.extend([
            f"Hit ({tname})",
            f"close_le1 ({tname})",
            f"p50 ({tname})",
            f"n_uncens ({tname})",
            f"insuf ({tname})",
        ])
    header.extend(["Settled", "Skips Attribution", "qb+1被抢?", "归因证据"])

    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join(["---"] * len(header)) + " |")

    for o in orders:
        row = [
            o["window"],
            f"`{o['order_id']}`",
            f"`{o['pool_cheap'][:10]}...`" if o["pool_cheap"] else "-",
            f"`{o['pool_expensive'][:10]}...`" if o["pool_expensive"] else "-",
        ]
        for tm in tables_meta:
            m = o["tables"][tm["name"]]
            hit_str = "✓" if m["hit"] else "✗"
            le1_str = f"{m['close_le1_frac']:.4f}" if m["close_le1_frac"] is not None else "-"
            p50_str = f"{m['duration_p50']:.1f}" if m["duration_p50"] is not None else "-"
            n_str = str(m["uncensored_n"]) if m["uncensored_n"] is not None else "-"
            insuf_str = "True" if m["insufficient"] else "False"
            row.extend([hit_str, le1_str, p50_str, n_str, insuf_str])

        stolen_str = "**是**" if o["is_competitor_qb1"] else "否"
        row.extend([
            o["settled_result"],
            o["skips_attribution"],
            stolen_str,
            o["stolen_reason"],
        ])
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    # Section 3: Threshold Sweep Table
    lines.extend([
        "## 3. 阈值扫描（Threshold Sweep Analysis）",
        "",
        "> **过滤规则说明**：",
        "> - 当池对充足且命中时：若 `close_le1_frac <= max_close_le1_frac` 放行（机会保留），`> max_close_le1_frac` 拦截（挡掉）。",
        "> - 当池对未命中或样本不足（insufficient）时：",
        ">   - **放行 (pass) 模式**：不过滤，默认放行；",
        ">   - **拦截 (block) 模式**：一律拦截，严格防护。",
        "",
    ])

    for tm in tables_meta:
        tname = tm["name"]
        lines.append(f"### 表：{tname}")
        lines.append("")
        lines.append("| 处理模式 (未命中/不足) | 阈值 (max_close_le1_frac) | 实盘总单 | 拦截总数 | 拦截被抢 (召回) | 拦截其他 (误拦) | 放行数 | 被抢拦截率 | 误拦其他率 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        sweep = sweep_by_table[tname]
        for row in sweep:
            mode_cn = "放行 (pass)" if row["mode"] == "pass" else "拦截 (block)"
            lines.append(
                f"| {mode_cn} | {row['threshold']:.2f} | {row['total_orders']} | "
                f"{row['blocked_total']} | {row['blocked_stolen']} / {row['total_stolen']} | "
                f"{row['blocked_other']} / {row['total_other']} | {row['passed_total']} | "
                f"{row['stolen_block_rate']*100:.1f}% | {row['other_block_rate']*100:.1f}% |"
            )
        lines.append("")

    # Section 4: Dropped Signals Opportunity Retention
    lines.extend([
        "## 4. 未发信号（dropped_signals）机会保留率与分布",
        "",
    ])
    for tm in tables_meta:
        tname = tm["name"]
        ds_info = dropped_by_table[tname]
        lines.append(f"### 表：{tname}")
        lines.append(f"- 信号总数：{ds_info['total']}，命中数：{ds_info['hits']}（{ds_info['hit_rate']*100:.1f}%），充足样本数：{ds_info['sufficient_count']}（{ds_info['sufficient_rate']*100:.1f}%）")
        if ds_info["distribution"] and ds_info["distribution"]["count"] > 0:
            d = ds_info["distribution"]
            lines.append(f"- **close_le1_frac 分布**：min={d['min']}, p10={d['p10']}, p25={d['p25']}, p50={d['p50']}, p75={d['p75']}, p90={d['p90']}, max={d['max']}, mean={d['mean']}")
        lines.append("")
        lines.append("| 处理模式 (未命中/不足) | 阈值 (max_close_le1_frac) | 保留机会数 | 信号总数 | 机会保留率 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for r in ds_info["retention"]:
            mode_cn = "放行 (pass)" if r["mode"] == "pass" else "拦截 (block)"
            lines.append(
                f"| {mode_cn} | {r['threshold']:.2f} | {r['passed']} | {r['total']} | {r['retention_rate']*100:.1f}% |"
            )
        lines.append("")

    # Section 5: Overall persistence table distribution
    lines.extend([
        "## 5. 持续性表全局 close_le1_frac 分布（充足样本池对）",
        "",
    ])
    for tm in tables_meta:
        tname = tm["name"]
        ov = overall_by_table[tname]
        d = ov["distribution"]
        lines.append(f"### 表：{tname}")
        lines.append(f"- 总池对数：{ov['total_pairs']}，充足样本数：{ov['sufficient_pairs']}，样本不足数：{ov['insufficient_pairs']}")
        if d["count"] > 0:
            lines.append(f"- **分位数分布**：min={d['min']}, p10={d['p10']}, p25={d['p25']}, p50={d['p50']}, p75={d['p75']}, p90={d['p90']}, max={d['max']}, mean={d['mean']}")
        lines.append("")
        lines.append("| 阈值门槛 (<= threshold) | 满足池对数 | 充足池对总数 | 全局占比 |")
        lines.append("| --- | --- | --- | --- |")
        for tc in ov["threshold_counts"]:
            lines.append(f"| <= {tc['threshold']:.2f} | {tc['count']} | {tc['total_sufficient']} | {tc['pct']*100:.1f}% |")
        lines.append("")

    lines.extend([
        "---",
        "*Report generated by tools/analysis/persist_threshold_check.py*",
    ])
    return "\n".join(lines)


def run_threshold_check(
    tables: Sequence[Tuple[str, Path]],
    window_dirs: Sequence[Path],
) -> Dict[str, Any]:
    """Execute complete threshold check pipeline across multiple tables and windows."""
    # 1. Load tables
    loaded_tables: Dict[str, Dict[str, Any]] = {}
    tables_meta: List[Dict[str, Any]] = []
    for name, path in tables:
        t = load_persistence_table(path)
        loaded_tables[name] = t
        suff_cnt = sum(1 for v in t.values() if not v.get("insufficient", False))
        tables_meta.append({
            "name": name,
            "path": str(path),
            "total_pairs": len(t),
            "sufficient_pairs": suff_cnt,
        })

    # 2. Load windows
    all_orders: List[Dict[str, Any]] = []
    all_dropped_signals: List[Dict[str, Any]] = []
    source_notes: List[str] = []

    for wdir in window_dirs:
        ords, dropped, src_note = load_window_orders(wdir)
        all_orders.extend(ords)
        all_dropped_signals.extend(dropped)
        if src_note and src_note != "None":
            source_notes.append(f"{wdir.name}: {src_note}")

    pool_source_summary = "; ".join(source_notes) if source_notes else "run/simulate.jsonl"

    # 3. Annotate orders with per-table metrics
    for o in all_orders:
        pc = o.get("pool_cheap")
        pe = o.get("pool_expensive")
        o["tables"] = {}
        for tm in tables_meta:
            tname = tm["name"]
            t = loaded_tables[tname]
            matched_key, stats = lookup_pair(t, pc, pe) if (pc and pe) else (None, None)
            hit = (stats is not None)
            o["tables"][tname] = {
                "hit": hit,
                "matched_key": matched_key,
                "close_le1_frac": stats.get("close_le1_frac") if hit else None,
                "duration_p50": stats.get("duration_p50") if hit else None,
                "uncensored_n": stats.get("uncensored_n") if hit else None,
                "insufficient": stats.get("insufficient", False) if hit else None,
            }

    # 4. Sweep and stats by table
    sweep_by_table: Dict[str, List[Dict[str, Any]]] = {}
    dropped_by_table: Dict[str, Dict[str, Any]] = {}
    overall_by_table: Dict[str, Dict[str, Any]] = {}

    for tm in tables_meta:
        tname = tm["name"]
        t = loaded_tables[tname]
        sweep_by_table[tname] = analyze_threshold_sweep(all_orders, t)
        dropped_by_table[tname] = analyze_dropped_signals(all_dropped_signals, t)
        overall_by_table[tname] = analyze_table_distribution(t)

    report_data = {
        "tables_meta": tables_meta,
        "window_dirs": [d.name for d in window_dirs],
        "pool_source_summary": pool_source_summary,
        "orders": all_orders,
        "total_dropped_signals": len(all_dropped_signals),
        "sweep_by_table": sweep_by_table,
        "dropped_by_table": dropped_by_table,
        "overall_by_table": overall_by_table,
    }
    return report_data


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pair Persistence Table Threshold Validator (Zero RPC)"
    )
    parser.add_argument(
        "--table",
        action="append",
        type=Path,
        required=True,
        help="Path to persistence table JSON (can specify multiple times)",
    )
    parser.add_argument(
        "--window-dir",
        action="append",
        type=Path,
        required=True,
        help="Path to window analysis directory (can specify multiple times)",
    )
    parser.add_argument(
        "--out-md",
        type=Path,
        default=None,
        help="Output Markdown report path",
    )
    parser.add_argument(
        "--out-json",
        type=Path,
        default=None,
        help="Output JSON summary path",
    )

    args = parser.parse_args(argv)

    # Format table names: table_1, table_2 or basename without suffix
    tables: List[Tuple[str, Path]] = []
    seen_names = set()
    for idx, p in enumerate(args.table):
        stem = p.stem.replace("pair_persistence_", "")
        if stem in seen_names or not stem:
            stem = f"table_{idx+1}"
        seen_names.add(stem)
        tables.append((stem, p))

    report_data = run_threshold_check(tables, args.window_dir)

    md_report = generate_markdown_report(report_data)

    if args.out_md:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md_report, encoding="utf-8")
        print(f"[*] Written Markdown report to {args.out_md}")

    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(report_data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"[*] Written JSON output to {args.out_json}")

    # Brief console summary
    print("=" * 70)
    print("PERSISTENCE THRESHOLD CHECK SUMMARY")
    print(f"Windows: {', '.join(report_data['window_dirs'])}")
    print(f"Total live orders: {len(report_data['orders'])}")
    for tm in report_data["tables_meta"]:
        tname = tm["name"]
        print(f"\n--- Table: {tname} ---")
        sweep = report_data["sweep_by_table"][tname]
        for row in sweep:
            if row["mode"] == "pass":
                print(
                    f"  [Pass mode] Max le1 <= {row['threshold']:.2f}: "
                    f"Blocked {row['blocked_total']}/{row['total_orders']} orders "
                    f"(Stolen: {row['blocked_stolen']}/{row['total_stolen']} [{row['stolen_block_rate']*100:.1f}%], "
                    f"Other: {row['blocked_other']}/{row['total_other']})"
                )
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())
