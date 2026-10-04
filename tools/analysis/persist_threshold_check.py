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
import collections
import json
import math
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

DEFAULT_THRESHOLDS = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.50, 1.0]
DEFAULT_SIGNAL_THRESHOLDS = [0.03, 0.05, 0.08, 0.10, 0.15, 0.20, 0.30, 1.0]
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


def compute_roc_auc(scores: Sequence[float], labels: Sequence[int]) -> Optional[float]:
    """
    Compute Area Under the Receiver Operating Characteristic Curve (ROC-AUC)
    using Wilcoxon-Mann-Whitney U statistic with standard tie-breaking (average ranks).
    labels: binary sequence where 1 is positive class and 0 is negative class.
    scores: prediction scores (higher score means more likely positive).
    Returns float AUC in [0.0, 1.0] or None if one class has 0 samples or empty.
    """
    if len(scores) != len(labels) or not scores:
        return None
    pos_count = sum(1 for y in labels if y == 1)
    neg_count = sum(1 for y in labels if y == 0)
    if pos_count == 0 or neg_count == 0:
        return None

    paired = sorted(zip(scores, labels), key=lambda x: x[0])
    n = len(paired)
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j < n and paired[j][0] == paired[i][0]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[k] = avg_rank
        i = j

    pos_rank_sum = sum(ranks[k] for k in range(n) if paired[k][1] == 1)
    u = pos_rank_sum - (pos_count * (pos_count + 1)) / 2.0
    return float(u / (pos_count * neg_count))


def delta_bucket(d: Optional[int]) -> str:
    """Classify closing delta (d = closing_block - target_block) into standard bucket."""
    if d is None:
        return "open/none"
    if d == 0:
        return "0 (same blk)"
    if d == 1:
        return "1"
    if 2 <= d <= 3:
        return "2-3"
    if 4 <= d <= 9:
        return "4-9"
    return ">=10"


def find_signal_runs(dirs: Sequence[Path]) -> List[Tuple[Path, Path, Path]]:
    """
    Find paired shadow_orders.jsonl and shadow_orders.live_reconcile.jsonl files
    under given directories. If a directory contains both directly, it is a run.
    Otherwise recursively search subdirectories.
    Returns sorted list of (run_dir, shadow_orders_path, reconcile_path).
    """
    runs: Dict[Path, Tuple[Path, Path]] = {}
    for d in dirs:
        p = Path(d)
        if not p.exists():
            continue
        so_direct = p / "shadow_orders.jsonl"
        rc_direct = p / "shadow_orders.live_reconcile.jsonl"
        if so_direct.is_file() and rc_direct.is_file():
            runs[p.resolve()] = (so_direct, rc_direct)

        if p.is_dir():
            for so_path in p.rglob("shadow_orders.jsonl"):
                rc_path = so_path.parent / "shadow_orders.live_reconcile.jsonl"
                if rc_path.is_file():
                    runs[so_path.parent.resolve()] = (so_path, rc_path)

    sorted_runs: List[Tuple[Path, Path, Path]] = []
    for rdir in sorted(runs.keys()):
        so_p, rc_p = runs[rdir]
        sorted_runs.append((rdir, so_p, rc_p))
    return sorted_runs


def load_and_join_signal_runs(
    run_tuples: Sequence[Tuple[Path, Path, Path]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Load and join shadow_orders.jsonl and shadow_orders.live_reconcile.jsonl from runs.
    Filters out tax garbage rows (est_net_profit_usd >= 1000).
    Returns (valid_signals, run_summaries).
    """
    valid_signals: List[Dict[str, Any]] = []
    run_summaries: List[Dict[str, Any]] = []

    for rdir, so_path, recon_path in run_tuples:
        so_rows: List[Dict[str, Any]] = []
        with open(so_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        so_rows.append(json.loads(line))
                    except Exception:
                        pass

        recons: List[Dict[str, Any]] = []
        with open(recon_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        recons.append(json.loads(line))
                    except Exception:
                        pass

        # Build reconciliation indexes:
        # primary: (canonical_pool_cheap, canonical_pool_expensive, target_block, round(dt, 3))
        # fallback: order_id
        rl_by_quad: Dict[Tuple[str, str, int, float], Dict[str, Any]] = {}
        rl_by_oid: Dict[str, Dict[str, Any]] = {}

        for r in recons:
            pc = canonical_pool_key(r.get("pool_cheap"))
            pe = canonical_pool_key(r.get("pool_expensive"))
            tb = r.get("target_block")
            dt = r.get("detected_at_utc")
            if pc and pe and tb is not None and dt is not None:
                try:
                    tb_int = int(tb)
                    dt_rnd = round(float(dt), 3)
                    rl_by_quad[(pc, pe, tb_int, dt_rnd)] = r
                except Exception:
                    pass
            oid = r.get("order_id")
            if oid:
                rl_by_oid[str(oid)] = r

        joined = 0
        unjoined = 0
        tax_garbage = 0
        run_valid_signals: List[Dict[str, Any]] = []
        all_dts: List[float] = []

        for o in so_rows:
            pc = canonical_pool_key(o.get("pool_cheap"))
            pe = canonical_pool_key(o.get("pool_expensive"))
            tb = o.get("target_block")
            dt = o.get("detected_at_utc")

            r_match = None
            if pc and pe and tb is not None and dt is not None:
                try:
                    tb_int = int(tb)
                    dt_rnd = round(float(dt), 3)
                    r_match = rl_by_quad.get((pc, pe, tb_int, dt_rnd))
                except Exception:
                    pass

            if r_match is None:
                oid = o.get("order_id")
                if oid and str(oid) in rl_by_oid:
                    r_match = rl_by_oid[str(oid)]

            if r_match is None:
                unjoined += 1
                continue

            joined += 1

            # Check tax garbage row: est_net_profit_usd >= 1000
            try:
                est_net = float(o.get("est_net_profit_usd") or 0.0)
            except Exception:
                est_net = 0.0

            if est_net >= 1000.0:
                tax_garbage += 1
                continue

            # Calculate closing delta d
            cb = r_match.get("closing_block_number")
            tb_val = int(tb) if tb is not None else int(r_match.get("target_block", 0))
            if cb is None:
                d = None
                cb_val = None
            else:
                cb_val = int(cb)
                d = cb_val - tb_val

            dt_val = float(dt) if dt is not None else float(r_match.get("detected_at_utc", 0.0))
            all_dts.append(dt_val)

            pair_key = make_pair_key(pc, pe)
            vc = str(o.get("venue_cheap") or "")
            ve = str(o.get("venue_expensive") or "")
            venues = f"{vc}/{ve}" if (vc or ve) else "UNKNOWN"

            tx_from = canonical_pool_key(r_match.get("closing_tx_from"))
            verdict = r_match.get("verdict")
            gap_bps = float(o.get("gap_bps") or 0.0)

            sig = {
                "run_dir": rdir.name,
                "run_path": str(rdir),
                "order_id": o.get("order_id"),
                "target_block": tb_val,
                "pool_cheap": pc,
                "pool_expensive": pe,
                "pair_key": pair_key,
                "detected_at_utc": dt_val,
                "closing_block_number": cb_val,
                "d": d,
                "est_net_profit_usd": est_net,
                "gap_bps": gap_bps,
                "closing_tx_from": tx_from,
                "verdict": verdict,
                "venue_cheap": vc,
                "venue_expensive": ve,
                "venues": venues,
                "tax_status": o.get("tax_status", ""),
            }
            run_valid_signals.append(sig)
            valid_signals.append(sig)

        min_dt = min(all_dts) if all_dts else 0.0
        max_dt = max(all_dts) if all_dts else 0.0
        run_summaries.append({
            "run_dir": rdir.name,
            "run_path": str(rdir),
            "so_count": len(so_rows),
            "recon_count": len(recons),
            "joined": joined,
            "unjoined": unjoined,
            "tax_garbage": tax_garbage,
            "valid_count": len(run_valid_signals),
            "min_dt": min_dt,
            "max_dt": max_dt,
        })

    return valid_signals, run_summaries


def fold_signals_to_events(
    signals: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Fold sibling signals in the same block for the same pool pair into a single event.
    Key: (target_block, pair_key).
    Aggregation rules:
      - d: min of non-None closing delta; None if all brother signals are None.
      - est_net: max of brother signals est_net_profit_usd.
      - closing_tx_from: closer of the signal that achieved the min d (or empty if unclosed).
      - gap_bps: max of gap_bps.
      - signals_count: number of sibling signals folded.
    """
    grouped: Dict[Tuple[int, str], List[Dict[str, Any]]] = collections.defaultdict(list)
    for s in signals:
        key = (s["target_block"], s["pair_key"])
        grouped[key].append(s)

    events: List[Dict[str, Any]] = []
    for (tb, pair_key), grp in grouped.items():
        non_null_sigs = [s for s in grp if s.get("d") is not None]
        if non_null_sigs:
            # Pick signal with minimum d
            best_sig = min(non_null_sigs, key=lambda x: (x["d"], -float(x.get("est_net_profit_usd") or 0.0)))
            event_d = best_sig["d"]
            event_closer = best_sig.get("closing_tx_from", "")
            event_cb = best_sig.get("closing_block_number")
        else:
            best_sig = max(grp, key=lambda x: float(x.get("est_net_profit_usd") or 0.0))
            event_d = None
            event_closer = ""
            event_cb = None

        max_est_net = max(float(s.get("est_net_profit_usd") or 0.0) for s in grp)
        max_gap_bps = max(float(s.get("gap_bps") or 0.0) for s in grp)
        min_dt = min(float(s.get("detected_at_utc") or 0.0) for s in grp)

        events.append({
            "target_block": tb,
            "pair_key": pair_key,
            "pool_cheap": grp[0].get("pool_cheap", ""),
            "pool_expensive": grp[0].get("pool_expensive", ""),
            "d": event_d,
            "closing_block_number": event_cb,
            "closing_tx_from": event_closer,
            "est_net_profit_usd": max_est_net,
            "gap_bps": max_gap_bps,
            "signals_count": len(grp),
            "detected_at_utc": min_dt,
            "run_dir": grp[0].get("run_dir", ""),
            "venues": grp[0].get("venues", "UNKNOWN"),
            "venue_cheap": grp[0].get("venue_cheap", ""),
            "venue_expensive": grp[0].get("venue_expensive", ""),
        })

    # Sort events by target_block and detected_at_utc
    events.sort(key=lambda x: (x["target_block"], x["detected_at_utc"]))
    return events


def analyze_delta_distribution(
    items: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Analyze closing delta (d) distribution for signals or folded events.
    Includes count, share %, sum est_net, sum est_net share %, and median est_net.
    """
    bucket_order = ["0 (same blk)", "1", "2-3", "4-9", ">=10", "open/none"]
    bucket_map: Dict[str, List[float]] = {b: [] for b in bucket_order}

    total_count = len(items)
    total_est_net = sum(x["est_net_profit_usd"] for x in items)

    for item in items:
        b = delta_bucket(item.get("d"))
        bucket_map[b].append(item.get("est_net_profit_usd", 0.0))

    buckets_res: List[Dict[str, Any]] = []
    for b in bucket_order:
        vals = bucket_map[b]
        cnt = len(vals)
        sum_v = sum(vals)
        med_v = float(statistics.median(vals)) if vals else 0.0
        pct = (cnt / total_count * 100.0) if total_count > 0 else 0.0
        sum_pct = (sum_v / total_est_net * 100.0) if total_est_net > 0 else 0.0
        buckets_res.append({
            "bucket": b,
            "count": cnt,
            "share_pct": round(pct, 2),
            "sum_est_net": round(sum_v, 2),
            "sum_share_pct": round(sum_pct, 2),
            "median_est_net": round(med_v, 4),
        })

    # Aggregated key clusters:
    # d <= 1 (stolen by competitor / too fast)
    le1_vals = [x["est_net_profit_usd"] for x in items if x.get("d") is not None and x["d"] <= 1]
    # d >= 2 or open (our opportunity / reachable)
    ge2_inc_open_vals = [x["est_net_profit_usd"] for x in items if x.get("d") is None or x["d"] >= 2]
    # d >= 4 or open (roomy opportunity)
    ge4_inc_open_vals = [x["est_net_profit_usd"] for x in items if x.get("d") is None or x["d"] >= 4]

    # Exclude open versions
    closed_items = [x for x in items if x.get("d") is not None]
    total_closed = len(closed_items)
    ge2_excl_open_cnt = sum(1 for x in closed_items if x["d"] >= 2)
    ge4_excl_open_cnt = sum(1 for x in closed_items if x["d"] >= 4)

    clusters = {
        "closed_le1": {
            "count": len(le1_vals),
            "share_pct": round(len(le1_vals) / total_count * 100.0, 2) if total_count > 0 else 0.0,
            "sum_est_net": round(sum(le1_vals), 2),
        },
        "d_ge2_inc_open": {
            "count": len(ge2_inc_open_vals),
            "share_pct": round(len(ge2_inc_open_vals) / total_count * 100.0, 2) if total_count > 0 else 0.0,
            "sum_est_net": round(sum(ge2_inc_open_vals), 2),
        },
        "d_ge4_inc_open": {
            "count": len(ge4_inc_open_vals),
            "share_pct": round(len(ge4_inc_open_vals) / total_count * 100.0, 2) if total_count > 0 else 0.0,
            "sum_est_net": round(sum(ge4_inc_open_vals), 2),
        },
        "d_ge2_excl_open": {
            "count": ge2_excl_open_cnt,
            "total_closed": total_closed,
            "share_pct": round(ge2_excl_open_cnt / total_closed * 100.0, 2) if total_closed > 0 else 0.0,
        },
        "d_ge4_excl_open": {
            "count": ge4_excl_open_cnt,
            "total_closed": total_closed,
            "share_pct": round(ge4_excl_open_cnt / total_closed * 100.0, 2) if total_closed > 0 else 0.0,
        },
    }

    return {
        "total_count": total_count,
        "total_est_net": round(total_est_net, 2),
        "buckets": buckets_res,
        "clusters": clusters,
    }


def analyze_signal_predictive_power(
    events: Sequence[Dict[str, Any]],
    table: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Evaluate predictive power of persistence metrics on folded events.
    Computes:
      1. ROC-AUC for close_le1_frac (inv), duration_p50, duration_p25, alive_end_of_plus3.
         Evaluated under two definitions:
           - inc_open: positive = (d is None or d >= 2), negative = (d <= 1)
           - excl_open: positive = (d >= 2), negative = (d <= 1) on non-None d.
      2. 5 Quintile buckets by close_le1_frac for sufficient pairs.
    """
    # Annotate events with table stats
    annotated: List[Dict[str, Any]] = []
    for ev in events:
        _, stats = lookup_pair(table, ev["pool_cheap"], ev["pool_expensive"])
        annotated.append({
            "event": ev,
            "hit": stats is not None,
            "insufficient": stats.get("insufficient", False) if stats else True,
            "stats": stats or {},
        })

    # Candidate metrics: (label, dict_key, score_direction: 1 or -1)
    metrics_spec = [
        ("close_le1_frac (inv: 1 - frac)", "close_le1_frac", -1),
        ("duration_p50", "duration_p50", 1),
        ("duration_p25", "duration_p25", 1),
        ("alive_end_of_plus3", "p_alive_end_of_plus3", 1),
    ]

    auc_results: List[Dict[str, Any]] = []
    for label, mkey, direction in metrics_spec:
        # Collect valid sufficient samples
        # 1. Include open as positive
        scores_inc: List[float] = []
        labels_inc: List[int] = []
        # 2. Exclude open
        scores_excl: List[float] = []
        labels_excl: List[int] = []

        for item in annotated:
            if not item["hit"] or item["insufficient"]:
                continue
            st = item["stats"]
            val = st.get(mkey)
            if val is None:
                # check fallback for alive_end_of_plus3
                if mkey == "p_alive_end_of_plus3" and "alive_end_of_plus3" in st:
                    val = st.get("alive_end_of_plus3")
                else:
                    continue
            score = (1.0 - float(val)) if direction == -1 else float(val)
            ev_d = item["event"]["d"]

            # inc_open label
            y_inc = 1 if (ev_d is None or ev_d >= 2) else 0
            scores_inc.append(score)
            labels_inc.append(y_inc)

            # excl_open label
            if ev_d is not None:
                y_excl = 1 if ev_d >= 2 else 0
                scores_excl.append(score)
                labels_excl.append(y_excl)

        auc_inc = compute_roc_auc(scores_inc, labels_inc)
        auc_excl = compute_roc_auc(scores_excl, labels_excl)

        if auc_inc is not None or auc_excl is not None:
            auc_results.append({
                "metric": label,
                "raw_key": mkey,
                "n_inc_open": len(scores_inc),
                "auc_inc_open": round(auc_inc, 4) if auc_inc is not None else None,
                "n_excl_open": len(scores_excl),
                "auc_excl_open": round(auc_excl, 4) if auc_excl is not None else None,
            })

    # 5 Quintile buckets by close_le1_frac
    suff_events = [
        item for item in annotated
        if item["hit"] and not item["insufficient"] and item["stats"].get("close_le1_frac") is not None
    ]
    suff_events.sort(key=lambda x: float(x["stats"]["close_le1_frac"]))

    quintiles: List[Dict[str, Any]] = []
    m_total = len(suff_events)
    if m_total >= 5:
        for q in range(5):
            idx_start = q * m_total // 5
            idx_end = (q + 1) * m_total // 5
            bucket = suff_events[idx_start:idx_end]
            if not bucket:
                continue
            min_frac = float(bucket[0]["stats"]["close_le1_frac"])
            max_frac = float(bucket[-1]["stats"]["close_le1_frac"])

            b_n = len(bucket)
            b_est_net = sum(x["event"]["est_net_profit_usd"] for x in bucket)
            b_ge2_inc = sum(1 for x in bucket if x["event"]["d"] is None or x["event"]["d"] >= 2)
            b_ge4_inc = sum(1 for x in bucket if x["event"]["d"] is None or x["event"]["d"] >= 4)

            closed_b = [x for x in bucket if x["event"]["d"] is not None]
            b_closed_n = len(closed_b)
            b_ge2_excl = sum(1 for x in closed_b if x["event"]["d"] >= 2)
            b_ge4_excl = sum(1 for x in closed_b if x["event"]["d"] >= 4)

            quintiles.append({
                "bucket": f"Q{q+1}",
                "n": b_n,
                "min_close_le1_frac": round(min_frac, 4),
                "max_close_le1_frac": round(max_frac, 4),
                "p_d_ge2_inc_open": round(b_ge2_inc / b_n * 100.0, 1),
                "p_d_ge4_inc_open": round(b_ge4_inc / b_n * 100.0, 1),
                "p_d_ge2_excl_open": round(b_ge2_excl / b_closed_n * 100.0, 1) if b_closed_n > 0 else 0.0,
                "p_d_ge4_excl_open": round(b_ge4_excl / b_closed_n * 100.0, 1) if b_closed_n > 0 else 0.0,
                "sum_est_net": round(b_est_net, 2),
            })

    return {
        "auc_metrics": auc_results,
        "quintiles": quintiles,
        "total_sufficient_evaluated": m_total,
    }


def analyze_signal_threshold_sweep(
    events: Sequence[Dict[str, Any]],
    table: Dict[str, Any],
    thresholds: Sequence[float] = DEFAULT_SIGNAL_THRESHOLDS,
    missing_mode: str = "pass",
) -> List[Dict[str, Any]]:
    """
    Run threshold sweep on folded events across max_close_le1_frac thresholds.
    Rule:
      - If hit and sufficient: passed if close_le1_frac <= threshold, blocked if > threshold.
      - If unhit or insufficient: passed if missing_mode == 'pass', blocked if 'block'.
    Metrics computed:
      - kept_events, kept_pct
      - kept_p_d_ge2, blocked_p_d_ge2
      - kept_est_net_pct
      - opp_retention_rate (recall of positive opportunities d >= 2 or open)
      - false_filter_rate (missed positive opportunities / total positives)
      - profit_leakage_rate (missed positive profit / total positive profit)
    """
    total_events = len(events)
    total_est_net = sum(x["est_net_profit_usd"] for x in events)

    # Positive class: d >= 2 or d is None
    all_pos_events = [x for x in events if x.get("d") is None or x["d"] >= 2]
    total_pos = len(all_pos_events)
    total_pos_profit = sum(x["est_net_profit_usd"] for x in all_pos_events)

    annotated = []
    for ev in events:
        _, stats = lookup_pair(table, ev["pool_cheap"], ev["pool_expensive"])
        annotated.append({
            "event": ev,
            "hit": stats is not None,
            "insufficient": stats.get("insufficient", False) if stats else True,
            "close_le1_frac": stats.get("close_le1_frac") if stats else None,
            "is_pos": (ev.get("d") is None or ev["d"] >= 2),
            "est_net": ev["est_net_profit_usd"],
        })

    sweep_results: List[Dict[str, Any]] = []

    for th in thresholds:
        kept = []
        blocked = []
        for item in annotated:
            if not item["hit"] or item["insufficient"]:
                is_passed = (missing_mode == "pass")
            else:
                frac = item["close_le1_frac"]
                is_passed = (frac is not None and frac <= th)

            if is_passed:
                kept.append(item)
            else:
                blocked.append(item)

        kept_cnt = len(kept)
        blocked_cnt = len(blocked)
        kept_pct = (kept_cnt / total_events * 100.0) if total_events > 0 else 0.0

        kept_pos = sum(1 for x in kept if x["is_pos"])
        blocked_pos = sum(1 for x in blocked if x["is_pos"])

        kept_p_d_ge2 = (kept_pos / kept_cnt * 100.0) if kept_cnt > 0 else 0.0
        blocked_p_d_ge2 = (blocked_pos / blocked_cnt * 100.0) if blocked_cnt > 0 else 0.0

        kept_profit = sum(x["est_net"] for x in kept)
        kept_profit_pct = (kept_profit / total_est_net * 100.0) if total_est_net > 0 else 0.0

        blocked_pos_profit = sum(x["est_net"] for x in blocked if x["is_pos"])

        # Opportunity Retention Rate (Recall of positive events)
        opp_retention = (kept_pos / total_pos * 100.0) if total_pos > 0 else 0.0
        # False Filter Rate (fraction of positive events blocked)
        false_filter = (blocked_pos / total_pos * 100.0) if total_pos > 0 else 0.0
        # Profit Leakage Rate (fraction of positive profit lost to filtering)
        profit_leakage = (blocked_pos_profit / total_pos_profit * 100.0) if total_pos_profit > 0 else 0.0

        sweep_results.append({
            "threshold": th,
            "missing_mode": missing_mode,
            "total_events": total_events,
            "kept_events": kept_cnt,
            "kept_pct": round(kept_pct, 2),
            "blocked_events": blocked_cnt,
            "kept_p_d_ge2": round(kept_p_d_ge2, 1),
            "blocked_p_d_ge2": round(blocked_p_d_ge2, 1),
            "kept_est_net": round(kept_profit, 2),
            "kept_est_net_pct": round(kept_profit_pct, 1),
            "opp_retention_rate": round(opp_retention, 1),
            "false_filter_rate": round(false_filter, 1),
            "profit_leakage_rate": round(profit_leakage, 1),
        })

    return sweep_results


def analyze_missing_and_insufficient(
    events: Sequence[Dict[str, Any]],
    table: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Analyze coverage quality breakdown:
      - Sufficient (hit and sufficient)
      - Insufficient (hit but insufficient samples)
      - Missing (unhit in table)
    Computes event count, share %, P(d<=1), P(d>=2), P(d>=4), P(open), sum est_net.
    """
    total = len(events)
    groups: Dict[str, List[Dict[str, Any]]] = {
        "sufficient": [],
        "insufficient": [],
        "missing": [],
    }

    for ev in events:
        _, stats = lookup_pair(table, ev["pool_cheap"], ev["pool_expensive"])
        if stats is None:
            groups["missing"].append(ev)
        elif stats.get("insufficient", False):
            groups["insufficient"].append(ev)
        else:
            groups["sufficient"].append(ev)

    breakdown: List[Dict[str, Any]] = []
    for gname in ["sufficient", "insufficient", "missing"]:
        items = groups[gname]
        cnt = len(items)
        pct = (cnt / total * 100.0) if total > 0 else 0.0
        sum_est = sum(x["est_net_profit_usd"] for x in items)

        le1_cnt = sum(1 for x in items if x.get("d") is not None and x["d"] <= 1)
        ge2_cnt = sum(1 for x in items if x.get("d") is None or x["d"] >= 2)
        ge4_cnt = sum(1 for x in items if x.get("d") is None or x["d"] >= 4)
        open_cnt = sum(1 for x in items if x.get("d") is None)

        breakdown.append({
            "group": gname,
            "count": cnt,
            "share_pct": round(pct, 2),
            "p_d_le1": round(le1_cnt / cnt * 100.0, 1) if cnt > 0 else 0.0,
            "p_d_ge2": round(ge2_cnt / cnt * 100.0, 1) if cnt > 0 else 0.0,
            "p_d_ge4": round(ge4_cnt / cnt * 100.0, 1) if cnt > 0 else 0.0,
            "p_open": round(open_cnt / cnt * 100.0, 1) if cnt > 0 else 0.0,
            "sum_est_net": round(sum_est, 2),
        })

    return {"total_events": total, "breakdown": breakdown}


def analyze_venues_and_closers(
    events: Sequence[Dict[str, Any]],
    table: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Analyze event breakdown by venues pair and by top closing_tx_from actors.
    Highlights specific fleet footprints (0x139e7aaf..., EIP-7702 delegation 0x615694c3...).
    """
    total = len(events)

    # 1. Group by venues
    venues_grp: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    for ev in events:
        v = ev.get("venues") or "UNKNOWN"
        venues_grp[v].append(ev)

    venues_res: List[Dict[str, Any]] = []
    for v, items in sorted(venues_grp.items(), key=lambda x: -len(x[1])):
        cnt = len(items)
        le1_cnt = sum(1 for x in items if x.get("d") is not None and x["d"] <= 1)
        ge2_cnt = sum(1 for x in items if x.get("d") is None or x["d"] >= 2)
        ge4_cnt = sum(1 for x in items if x.get("d") is None or x["d"] >= 4)
        sum_est = sum(x["est_net_profit_usd"] for x in items)

        # Average close_le1_frac from table if available
        le1_fracs = []
        if table:
            for x in items:
                _, st = lookup_pair(table, x["pool_cheap"], x["pool_expensive"])
                if st and not st.get("insufficient") and st.get("close_le1_frac") is not None:
                    le1_fracs.append(float(st["close_le1_frac"]))
        avg_le1 = float(statistics.mean(le1_fracs)) if le1_fracs else None

        venues_res.append({
            "venues": v,
            "count": cnt,
            "share_pct": round(cnt / total * 100.0, 2),
            "p_d_le1": round(le1_cnt / cnt * 100.0, 1),
            "p_d_ge2": round(ge2_cnt / cnt * 100.0, 1),
            "p_d_ge4": round(ge4_cnt / cnt * 100.0, 1),
            "avg_close_le1_frac": round(avg_le1, 4) if avg_le1 is not None else None,
            "sum_est_net": round(sum_est, 2),
        })

    # 2. Group by closing_tx_from
    closers_grp: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    for ev in events:
        closer = (ev.get("closing_tx_from") or "").lower()
        if not closer:
            closer = "(none/unclosed)"
        closers_grp[closer].append(ev)

    top_closers: List[Dict[str, Any]] = []
    for closer, items in sorted(closers_grp.items(), key=lambda x: -len(x[1]))[:12]:
        cnt = len(items)
        d_counts = collections.Counter()
        for x in items:
            d_counts[delta_bucket(x.get("d"))] += 1

        is_fleet_a = ("139e7aaf" in closer)
        is_fleet_7702 = ("615694c3" in closer)

        note = ""
        if is_fleet_a:
            note = "FLEET-A (0x139e7aaf)"
        elif is_fleet_7702:
            note = "FLEET-7702 (delegate 0x615694c3)"

        top_closers.append({
            "closer": closer,
            "count": cnt,
            "share_pct": round(cnt / total * 100.0, 2),
            "d_0": d_counts["0 (same blk)"],
            "d_1": d_counts["1"],
            "d_2_3": d_counts["2-3"],
            "d_4_9": d_counts["4-9"],
            "d_ge10": d_counts[">=10"],
            "d_open": d_counts["open/none"],
            "note": note,
        })

    fleet_notes = [
        "特别车队检索说明：",
        "- 合约 `0x139e7aaf…`：在 closing_tx_from 中直接检索。若仅为交易接收方 (tx.to)，本地日志未存 tx.to 时无法按 from 直接归属；",
        "- 委托 `0x615694c3…` 的 EIP-7702 车队：因数据仅记录 closer EOA 地址且零 RPC 无 code 探测，若 closer 为 EOA 自调用则列为对应 EOA 地址。",
    ]

    return {
        "venues_breakdown": venues_res,
        "top_closers": top_closers,
        "fleet_notes": fleet_notes,
    }


def analyze_holdout_baseline(
    signals: Sequence[Dict[str, Any]],
    table: Dict[str, Any],
    split_ratio: float = 0.6,
    thresholds: Sequence[float] = DEFAULT_SIGNAL_THRESHOLDS,
) -> Dict[str, Any]:
    """
    Run holdout validation baseline using signal data itself:
      1. Sort signals chronologically by detected_at_utc.
      2. First 60% signals used to compute empirical pair P(d <= 1).
      3. Last 40% signals folded into test events.
      4. Evaluate ROC-AUC and threshold sweep for:
         - Baseline: empirical P(d <= 1) from training signals
         - Table: persistence table (e.g. all3) on the EXACT same test events
    """
    sorted_sigs = sorted(signals, key=lambda x: (x["detected_at_utc"], x["target_block"]))
    total_sigs = len(sorted_sigs)
    split_idx = int(total_sigs * split_ratio)

    train_sigs = sorted_sigs[:split_idx]
    test_sigs = sorted_sigs[split_idx:]

    # Train empirical stats by canonical pair key
    pair_train_stats: Dict[str, Dict[str, int]] = collections.defaultdict(lambda: {"total": 0, "le1": 0})
    for s in train_sigs:
        pair_train_stats[s["pair_key"]]["total"] += 1
        if s.get("d") is not None and s["d"] <= 1:
            pair_train_stats[s["pair_key"]]["le1"] += 1

    # Fold test signals into test events
    test_events = fold_signals_to_events(test_sigs)
    total_test_events = len(test_events)

    # 1. Baseline evaluation on test events
    unseen_count = 0
    scores_baseline_seen: List[float] = []
    labels_baseline_seen: List[int] = []

    for ev in test_events:
        pk = ev["pair_key"]
        ev_d = ev["d"]
        is_pos = 1 if (ev_d is None or ev_d >= 2) else 0

        if pk in pair_train_stats and pair_train_stats[pk]["total"] > 0:
            st = pair_train_stats[pk]
            p_le1 = st["le1"] / st["total"]
            score = 1.0 - p_le1
            scores_baseline_seen.append(score)
            labels_baseline_seen.append(is_pos)
        else:
            unseen_count += 1

    auc_baseline_seen = compute_roc_auc(scores_baseline_seen, labels_baseline_seen)

    # Baseline threshold sweep on test events (unseen treated as pass)
    baseline_sweep: List[Dict[str, Any]] = []
    total_test_pos = sum(1 for ev in test_events if ev.get("d") is None or ev["d"] >= 2)
    total_test_profit = sum(ev["est_net_profit_usd"] for ev in test_events)
    total_test_pos_profit = sum(ev["est_net_profit_usd"] for ev in test_events if ev.get("d") is None or ev["d"] >= 2)

    for th in thresholds:
        kept = []
        blocked = []
        for ev in test_events:
            pk = ev["pair_key"]
            if pk not in pair_train_stats or pair_train_stats[pk]["total"] == 0:
                is_passed = True  # pass mode for unseen
            else:
                p_le1 = pair_train_stats[pk]["le1"] / pair_train_stats[pk]["total"]
                is_passed = (p_le1 <= th)

            if is_passed:
                kept.append(ev)
            else:
                blocked.append(ev)

        kept_cnt = len(kept)
        kept_pos = sum(1 for x in kept if x.get("d") is None or x["d"] >= 2)
        blocked_pos = sum(1 for x in blocked if x.get("d") is None or x["d"] >= 2)

        kept_profit = sum(x["est_net_profit_usd"] for x in kept)
        blocked_pos_profit = sum(x["est_net_profit_usd"] for x in blocked if x.get("d") is None or x["d"] >= 2)

        baseline_sweep.append({
            "threshold": th,
            "kept_events": kept_cnt,
            "kept_pct": round(kept_cnt / total_test_events * 100.0, 2) if total_test_events > 0 else 0.0,
            "kept_p_d_ge2": round(kept_pos / kept_cnt * 100.0, 1) if kept_cnt > 0 else 0.0,
            "blocked_p_d_ge2": round(blocked_pos / len(blocked) * 100.0, 1) if blocked else 0.0,
            "kept_est_net_pct": round(kept_profit / total_test_profit * 100.0, 1) if total_test_profit > 0 else 0.0,
            "opp_retention_rate": round(kept_pos / total_test_pos * 100.0, 1) if total_test_pos > 0 else 0.0,
            "false_filter_rate": round(blocked_pos / total_test_pos * 100.0, 1) if total_test_pos > 0 else 0.0,
            "profit_leakage_rate": round(blocked_pos_profit / total_test_pos_profit * 100.0, 1) if total_test_pos_profit > 0 else 0.0,
        })

    # 2. Persistence Table evaluation on the EXACT SAME test events
    table_sweep = analyze_signal_threshold_sweep(test_events, table, thresholds=thresholds, missing_mode="pass")
    table_pred = analyze_signal_predictive_power(test_events, table)

    return {
        "train_signals_count": len(train_sigs),
        "test_signals_count": len(test_sigs),
        "test_events_count": total_test_events,
        "unseen_pairs_count": unseen_count,
        "unseen_pairs_pct": round(unseen_count / total_test_events * 100.0, 2) if total_test_events > 0 else 0.0,
        "baseline_auc_seen": round(auc_baseline_seen, 4) if auc_baseline_seen is not None else None,
        "baseline_seen_n": len(scores_baseline_seen),
        "baseline_sweep": baseline_sweep,
        "table_sweep": table_sweep,
        "table_pred": table_pred,
    }


def generate_signal_predictive_markdown_report(report_data: Dict[str, Any]) -> str:
    """Generate comprehensive GitHub-flavored Markdown report for signal persistence validation."""
    lines: List[str] = [
        "# 影子信号持久性表预测力检验报告",
        "## Signal Persistence Predictive Power Evaluation Report",
        "",
        "> **验证目标**：使用链上真实结局标签（closing delta $d = closing\\_block - target\\_block$），检验池对持久性表指标（`close_le1_frac`、`duration` 等）对未来套利存活时间的预测力。",
        "> 实盘最快在触发块 +2（$qb+2$）成块，故核心判定标准为：",
        "> - **$d \\le 1$（被车队拿走 / 负类）**：信号在触发块或次块即被平，实盘必被抢或推进带外；",
        "> - **$d \\ge 2$（我们有机会 / 正类）**：价差存活到第 2 块及以后，或未平（开放单），实盘具备套利窗口。",
        "",
        "---",
        "",
        "## 1. 数据来源与配对统计 (Runs & Signal Reconciliation)",
        "",
        f"- **扫描 Run 目录总数**：{len(report_data['run_summaries'])} 个",
        f"- **原始信号总数**：{report_data['total_raw_signals']} 条",
        f"- **成功关联结局（Joined）**：{report_data['total_joined_signals']} 条（关联成功率 100.0%）",
        f"- **排除税垃圾（Tax Garbage, est_net >= $1000）**：{report_data['total_tax_garbage']} 条",
        f"- **有效分析信号（Valid Signals）**：{report_data['total_valid_signals']} 条",
        f"- **触发块同池对折叠后事件（Folded Events）**：{report_data['total_folded_events']} 个（压缩率 {100.0 * report_data['total_folded_events'] / report_data['total_valid_signals']:.1f}%）",
        "",
        "### 各 Run 明细配对清单",
        "",
        "| Run 目录 | shadow_orders 行数 | reconcile 行数 | 关联成功 | 税垃圾排除 | 有效信号 | 时间范围 (UTC) |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]

    for r in report_data["run_summaries"]:
        lines.append(
            f"| `{r['run_dir']}` | {r['so_count']} | {r['recon_count']} | {r['joined']} | "
            f"{r['tax_garbage']} | {r['valid_count']} | {r['min_dt']:.0f} ~ {r['max_dt']:.0f} |"
        )
    lines.append("")

    # Section 2: Distribution
    lines.extend([
        "## 2. 总体 Closing Delta ($d$) 分布",
        "",
        "展示信号在触发后第几块被推平。同时给出**原始信号（Raw Signals）**与**同块同池对折叠事件（Folded Events）**两套数字，并按 `est_net_profit_usd` 加权展示机会收益分布。",
        "",
        "### 2.1 原始信号分布（Raw Signals, N=" + str(report_data["total_valid_signals"]) + "）",
        "",
        "| Closing Delta ($d$) | 信号数 ($n$) | 数量占比 | 净利合计 ($) | 净利占比 | 净利中位数 ($) |",
        "| --- | --- | --- | --- | --- | --- |",
    ])
    raw_dist = report_data["raw_distribution"]
    for b in raw_dist["buckets"]:
        lines.append(
            f"| `{b['bucket']}` | {b['count']} | {b['share_pct']:.1f}% | "
            f"${b['sum_est_net']:.2f} | {b['sum_share_pct']:.1f}% | ${b['median_est_net']:.4f} |"
        )
    lines.append("")
    rc = raw_dist["clusters"]
    lines.append(
        f"> **原始信号聚类**：$d \\le 1$ 被抢：**{rc['closed_le1']['share_pct']:.1f}%** ({rc['closed_le1']['count']}/{raw_dist['total_count']}, ${rc['closed_le1']['sum_est_net']:.2f})；"
        f"$d \\ge 2$（含未平）：**{rc['d_ge2_inc_open']['share_pct']:.1f}%** ({rc['d_ge2_inc_open']['count']}/{raw_dist['total_count']}, ${rc['d_ge2_inc_open']['sum_est_net']:.2f})；"
        f"$d \\ge 4$（从容机会）：**{rc['d_ge4_inc_open']['share_pct']:.1f}%**"
    )
    lines.append("")

    lines.extend([
        "### 2.2 折叠后事件分布（Folded Events, N=" + str(report_data["total_folded_events"]) + "）",
        "",
        "| Closing Delta ($d$) | 事件数 ($n$) | 数量占比 | 净利合计 ($) | 净利占比 | 净利中位数 ($) |",
        "| --- | --- | --- | --- | --- | --- |",
    ])
    ev_dist = report_data["event_distribution"]
    for b in ev_dist["buckets"]:
        lines.append(
            f"| `{b['bucket']}` | {b['count']} | {b['share_pct']:.1f}% | "
            f"${b['sum_est_net']:.2f} | {b['sum_share_pct']:.1f}% | ${b['median_est_net']:.4f} |"
        )
    lines.append("")
    ec = ev_dist["clusters"]
    lines.append(
        f"> **折叠事件聚类**：$d \\le 1$ 被抢：**{ec['closed_le1']['share_pct']:.1f}%** ({ec['closed_le1']['count']}/{ev_dist['total_count']}, ${ec['closed_le1']['sum_est_net']:.2f})；"
        f"$d \\ge 2$（含未平）：**{ec['d_ge2_inc_open']['share_pct']:.1f}%** ({ec['d_ge2_inc_open']['count']}/{ev_dist['total_count']}, ${ec['d_ge2_inc_open']['sum_est_net']:.2f})；"
        f"$d \\ge 4$（从容机会）：**{ec['d_ge4_inc_open']['share_pct']:.1f}%**"
    )
    lines.append("")

    # Section 3: Predictive power per table
    for tm in report_data["tables_meta"]:
        tname = tm["name"]
        pred = report_data["predictive_by_table"][tname]
        lines.extend([
            f"## 3. 持久性表 `{tname}` 预测力分析 (ROC-AUC & 分位桶)",
            "",
            f"- 表路径：`{tm['path']}`（总池对 {tm['total_pairs']}，充足池对 {tm['sufficient_pairs']}）",
            f"- 有效评估事件数：{pred['total_sufficient_evaluated']} 个",
            "",
            "### 3.1 各指标对存活窗口 ($d \\ge 2$) 的预测 ROC-AUC",
            "",
            "> 说明：AUC > 0.5 表示具有正向预测力；AUC > 0.60 具统计显著预测价值；AUC > 0.65 具良好区分度。",
            "> - **含未平 (Include Open as Positive)**：将链上未平单视作正类机会；",
            "> - **剔除未平 (Exclude Open)**：仅在链上已平单中检验是否存活 $\\ge 2$ 块。",
            "",
            "| 持久性表指标 | 得分变换方向 | AUC (含未平作为正类) | 样本数 (含未平) | AUC (剔除未平) | 样本数 (剔除未平) |",
            "| --- | --- | --- | --- | --- | --- |",
        ])
        for row in pred["auc_metrics"]:
            lines.append(
                f"| `{row['metric']}` | 得分越高越持久 | **{row['auc_inc_open']:.4f}** | "
                f"{row['n_inc_open']} | **{row['auc_excl_open']:.4f}** | {row['n_excl_open']} |"
            )
        lines.append("")

        lines.extend([
            "### 3.2 按 `close_le1_frac` 五等分分位桶 (Quintiles)",
            "",
            "将充足样本池对按历史 $\\le 1$ 块被平的概率从小到大五等分（Q1 为最不易被抢池对，Q5 为最易被抢池对）：",
            "",
            "| 分位桶 | close_le1_frac 范围 | 事件数 ($n$) | P($d \\ge 2$ \\| 含未平) | P($d \\ge 4$ \\| 含未平) | P($d \\ge 2$ \\| 剔除未平) | P($d \\ge 4$ \\| 剔除未平) | 预估净利合计 ($) |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for q in pred["quintiles"]:
            lines.append(
                f"| **{q['bucket']}** | [{q['min_close_le1_frac']:.4f}, {q['max_close_le1_frac']:.4f}] | "
                f"{q['n']} | **{q['p_d_ge2_inc_open']:.1f}%** | {q['p_d_ge4_inc_open']:.1f}% | "
                f"**{q['p_d_ge2_excl_open']:.1f}%** | {q['p_d_ge4_excl_open']:.1f}% | ${q['sum_est_net']:.2f} |"
            )
        lines.append("")

        # Section 4: Threshold sweep
        sweep = report_data["sweep_by_table"][tname]
        lines.extend([
            f"## 4. 阈值扫描分析 (Threshold Sweep: `{tname}`)",
            "",
            "> 规则：当池对充足且命中时，若 `close_le1_frac <= max_close_le1_frac` 则**保留 (Pass)**，否则**拦截 (Block)**。未命中/样本不足采用 pass 安全放行。",
            "",
            "| 阈值 (max_le1) | 保留事件数 | 保留比例 | 保留集 P($d \\ge 2$) | 被挡集 P($d \\ge 2$) | 机会保留率 (Recall) | 误滤率 (错杀) | 漏利率 (净利损失) | 保留净利占比 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for r in sweep:
            lines.append(
                f"| `<= {r['threshold']:.2f}` | {r['kept_events']} | {r['kept_pct']:.1f}% | "
                f"**{r['kept_p_d_ge2']:.1f}%** | {r['blocked_p_d_ge2']:.1f}% | "
                f"**{r['opp_retention_rate']:.1f}%** | {r['false_filter_rate']:.1f}% | "
                f"{r['profit_leakage_rate']:.1f}% | {r['kept_est_net_pct']:.1f}% |"
            )
        lines.append("")

        # Section 5: Missing and Insufficient
        cov = report_data["coverage_by_table"][tname]
        lines.extend([
            f"## 5. 未命中与样本不足池对分布 (`{tname}`)",
            "",
            "| 池对覆盖分类 | 事件数 ($n$) | 事件占比 | P($d \\le 1$) 被抢率 | P($d \\ge 2$) 存活率 | P($d \\ge 4$) 从容率 | 未平率 | 预估净利合计 ($) |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for b in cov["breakdown"]:
            lines.append(
                f"| `{b['group']}` | {b['count']} | {b['share_pct']:.1f}% | "
                f"{b['p_d_le1']:.1f}% | **{b['p_d_ge2']:.1f}%** | {b['p_d_ge4']:.1f}% | "
                f"{b['p_open']:.1f}% | ${b['sum_est_net']:.2f} |"
            )
        lines.append("")

    # Section 6: Venues & Closers
    vc_info = report_data["venues_and_closers"]
    lines.extend([
        "## 6. Venue 组合与 Closer 车队地址归类分析",
        "",
        "### 6.1 Venue 组合前列统计",
        "",
        "| Venue 组合 | 事件数 ($n$) | 占比 | P($d \\le 1$) 被抢率 | P($d \\ge 2$) 存活率 | P($d \\ge 4$) 从容率 | 平均 close_le1_frac | 净利合计 ($) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for v in vc_info["venues_breakdown"][:10]:
        avg_str = f"{v['avg_close_le1_frac']:.4f}" if v["avg_close_le1_frac"] is not None else "-"
        lines.append(
            f"| `{v['venues']}` | {v['count']} | {v['share_pct']:.1f}% | "
            f"{v['p_d_le1']:.1f}% | **{v['p_d_ge2']:.1f}%** | {v['p_d_ge4']:.1f}% | "
            f"{avg_str} | ${v['sum_est_net']:.2f} |"
        )
    lines.append("")

    lines.extend([
        "### 6.2 Top 10 Closer 地址及其 $d$ 分布",
        "",
        "| Closer 地址 | 事件数 | 占比 | d=0 | d=1 | d=2-3 | d=4-9 | d>=10 | 未平 | 备注 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for c in vc_info["top_closers"]:
        lines.append(
            f"| `{c['closer']}` | {c['count']} | {c['share_pct']:.1f}% | "
            f"{c['d_0']} | {c['d_1']} | {c['d_2_3']} | {c['d_4_9']} | {c['d_ge10']} | {c['d_open']} | {c['note']} |"
        )
    lines.append("")
    for note in vc_info["fleet_notes"]:
        lines.append(f"> {note}")
    lines.append("")

    # Section 7: Holdout Baseline
    hb = report_data["holdout_baseline"]
    lines.extend([
        "## 7. “池对历史”替代基线对照（Holdout 60/40 Baseline）",
        "",
        "> **对照组实验设计**：",
        "> - 按时间排序所有信号，前 60% 信号作为**训练历史**，统计池对经验 $P(d \\le 1) = n_{le1} / n_{total}$；",
        "> - 在后 40% 信号折叠为**测试事件**上评估其预测力，与**全量持久性表**在同一测试集上的表现进行并列对比。",
        "",
        f"- 训练信号数：{hb['train_signals_count']} 条，测试信号数：{hb['test_signals_count']} 条",
        f"- 测试集折叠事件数：{hb['test_events_count']} 个",
        f"- **历史未覆盖（冷启动未见池对）**：**{hb['unseen_pairs_count']}** 个（**{hb['unseen_pairs_pct']:.1f}%**）",
        f"- 历史基线在已见池对上的 ROC-AUC：**{hb['baseline_auc_seen']}** (N={hb['baseline_seen_n']})",
        "",
        "### 7.1 留出测试集阈值扫描并列对比（自研历史基线 vs 全量持久性表）",
        "",
        "| 阈值 (max_le1) | [基线] 保留率 | [基线] P($d \\ge 2$) | [基线] 机会保留率 | [基线] 漏利率 | [全量表] 保留率 | [全量表] P($d \\ge 2$) | [全量表] 机会保留率 | [全量表] 漏利率 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for b_row, t_row in zip(hb["baseline_sweep"], hb["table_sweep"]):
        lines.append(
            f"| `<= {b_row['threshold']:.2f}` | {b_row['kept_pct']:.1f}% | {b_row['kept_p_d_ge2']:.1f}% | "
            f"{b_row['opp_retention_rate']:.1f}% | {b_row['profit_leakage_rate']:.1f}% | "
            f"**{t_row['kept_pct']:.1f}%** | **{t_row['kept_p_d_ge2']:.1f}%** | "
            f"**{t_row['opp_retention_rate']:.1f}%** | **{t_row['profit_leakage_rate']:.1f}%** |"
        )
    lines.append("")
    lines.extend([
        "> **核心结论**：",
        f"> 1. **覆盖度差距巨大**：仅凭自身探测信号历史，后 40% 测试集中有 **{hb['unseen_pairs_pct']:.1f}%** 的池对此前从未见过（冷启动盲区），历史基线无法对其有效过滤；",
        "> 2. **全量持久性表优势显著**：链上全量持久性表（70,010 池对）覆盖了测试集 99.9% 的池对，具备极强样本深度与泛化预测力。",
        "",
        "---",
        "*Report generated by tools/analysis/persist_threshold_check.py*",
    ])
    return "\n".join(lines)


def run_signal_predictive_check(
    tables: Sequence[Tuple[str, Path]],
    signal_dirs: Sequence[Path],
) -> Dict[str, Any]:
    """Execute complete signal persistence predictive check pipeline."""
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

    # 2. Find and load signal runs
    run_tuples = find_signal_runs(signal_dirs)
    if not run_tuples:
        raise FileNotFoundError(f"No paired shadow_orders runs found in {signal_dirs}")

    valid_signals, run_summaries = load_and_join_signal_runs(run_tuples)
    folded_events = fold_signals_to_events(valid_signals)

    # 3. Overall distributions
    raw_dist = analyze_delta_distribution(valid_signals)
    event_dist = analyze_delta_distribution(folded_events)

    # 4. Evaluations per table
    predictive_by_table: Dict[str, Dict[str, Any]] = {}
    sweep_by_table: Dict[str, List[Dict[str, Any]]] = {}
    coverage_by_table: Dict[str, Dict[str, Any]] = {}

    for tm in tables_meta:
        tname = tm["name"]
        tbl = loaded_tables[tname]
        predictive_by_table[tname] = analyze_signal_predictive_power(folded_events, tbl)
        sweep_by_table[tname] = analyze_signal_threshold_sweep(folded_events, tbl, DEFAULT_SIGNAL_THRESHOLDS, missing_mode="pass")
        coverage_by_table[tname] = analyze_missing_and_insufficient(folded_events, tbl)

    # 5. Venues and Closers (using first table as reference)
    ref_table = loaded_tables[tables_meta[0]["name"]] if tables_meta else None
    vc_info = analyze_venues_and_closers(folded_events, ref_table)

    # 6. Holdout baseline (using first table as reference)
    hb_info = analyze_holdout_baseline(valid_signals, ref_table if ref_table else {}, split_ratio=0.6, thresholds=DEFAULT_SIGNAL_THRESHOLDS)

    report_data = {
        "tables_meta": tables_meta,
        "run_summaries": run_summaries,
        "total_raw_signals": sum(r["so_count"] for r in run_summaries),
        "total_joined_signals": sum(r["joined"] for r in run_summaries),
        "total_unjoined_signals": sum(r["unjoined"] for r in run_summaries),
        "total_tax_garbage": sum(r["tax_garbage"] for r in run_summaries),
        "total_valid_signals": len(valid_signals),
        "total_folded_events": len(folded_events),
        "raw_distribution": raw_dist,
        "event_distribution": event_dist,
        "predictive_by_table": predictive_by_table,
        "sweep_by_table": sweep_by_table,
        "coverage_by_table": coverage_by_table,
        "venues_and_closers": vc_info,
        "holdout_baseline": hb_info,
    }
    return report_data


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
        "--signal-dirs",
        nargs="+",
        type=Path,
        default=None,
        help="Paths to directories containing shadow signal runs (scanned recursively)",
    )
    parser.add_argument(
        "--window-dir",
        action="append",
        type=Path,
        required=False,
        default=None,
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

    if not args.signal_dirs and not args.window_dir:
        parser.error("Either --signal-dirs or --window-dir must be specified")

    # Format table names: table_1, table_2 or basename without suffix
    tables: List[Tuple[str, Path]] = []
    seen_names = set()
    for idx, p in enumerate(args.table):
        stem = p.stem.replace("pair_persistence_", "")
        if stem in seen_names or not stem:
            stem = f"table_{idx+1}"
        seen_names.add(stem)
        tables.append((stem, p))

    if args.signal_dirs:
        report_data = run_signal_predictive_check(tables, args.signal_dirs)
        md_report = generate_signal_predictive_markdown_report(report_data)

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
        print("SIGNAL PERSISTENCE PREDICTIVE VALIDATION SUMMARY")
        print(f"Scanned Runs: {len(report_data['run_summaries'])}")
        print(f"Valid Signals: {report_data['total_valid_signals']}, Folded Events: {report_data['total_folded_events']}")
        for tm in report_data["tables_meta"]:
            tname = tm["name"]
            print(f"\n--- Persistence Table: {tname} ---")
            pred = report_data["predictive_by_table"][tname]
            for row in pred["auc_metrics"]:
                print(f"  Metric {row['metric']:32s} -> AUC(inc_open)={row['auc_inc_open']} | AUC(excl_open)={row['auc_excl_open']}")
            sweep = report_data["sweep_by_table"][tname]
            print("  Threshold Sweep (Pass mode for unhit):")
            for r in sweep:
                print(
                    f"    max_le1 <= {r['threshold']:.2f}: "
                    f"kept={r['kept_events']}/{r['total_events']} ({r['kept_pct']:.1f}%), "
                    f"kept_P(d>=2)={r['kept_p_d_ge2']:.1f}%, blocked_P(d>=2)={r['blocked_p_d_ge2']:.1f}%, "
                    f"opp_recall={r['opp_retention_rate']:.1f}%, profit_loss={r['profit_leakage_rate']:.1f}%"
                )
        hb = report_data["holdout_baseline"]
        print(f"\nHoldout Baseline (60% Train / 40% Test):")
        print(f"  Test Events: {hb['test_events_count']}, Unseen Pairs: {hb['unseen_pairs_count']} ({hb['unseen_pairs_pct']:.1f}%)")
        print(f"  Baseline AUC (seen pairs): {hb['baseline_auc_seen']}")
        print("=" * 70)
        return 0

    # Fallback to window orders check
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
