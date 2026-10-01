#!/usr/bin/env python3
"""
tools/shadow/analyze_local_audit.py -- R20-LPAUDIT offline analysis script for local_audit.jsonl.

Reads local_audit.jsonl and produces precision, recall, latency, and gate threshold verdicts
stratified by pool type (V2, V3, V4, hooked, total), with zero RPC calls.

Threshold criteria from LOCAL_QUOTE_READINESS_20261001_CN.md:
  - G2: |delta_gross| p99 <= 3bps AND p99 <= $0.03.
    R20-LQ2: judged on CLEAN rows only = rows where neither leg's pool saw a later swap in the signal's block
    (later_same_block_swap_cheap/expensive both False; the on-chain quote reads end-of-block state, the local
    estimate stops at the signal log -- SQ5 section 1). The all-rows p99 is still reported, as a reference. A file
    without those fields (e.g. SQ5) has no clean rows: the clean G2 is N/A (not a pass).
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
import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.local_audit import DROP_CANDIDATE_REASON_PREFIXES, is_drop_candidate_reason  # noqa: E402
from tools.shadow.unsupported_variants import UnsupportedV3Variants, load_unsupported_v3_variants  # noqa: E402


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


def row_to_prescreen_result(row: Dict[str, Any]) -> Dict[str, Any]:
    """R20-LPON-FIX2: an audit row -> the dict shape `local_quote.prescreen_decide` takes (the SAME fields the pipeline's
    on path hands it: ok / reason / per-direction net+size / best size / window ages / partial-grid verdict).
    `partial_grid_reason` is only set when the row carries `local_partial_grid_reason`; a row without it (pre-FIX2
    file) has no grid information, which prescreen_decide treats as untrusted (fail-open). Rows from before the
    per-direction fields existed fall back to the single best-point net."""
    ok = bool(row.get("local_ok"))
    res: Dict[str, Any] = {
        "ok": ok, "reason": "OK" if ok else str(row.get("local_reason") or ""),
        "best_size_usd": _num(row.get("local_best_size_usd")),
        "window_age_s_cheap": _num(row.get("window_age_s_cheap")),
        "window_age_s_expensive": _num(row.get("window_age_s_expensive")),
    }
    if "local_dir1_net_usd" in row or "local_dir2_net_usd" in row:
        res["dir1_net_usd"] = _num(row.get("local_dir1_net_usd"))
        res["dir1_size_usd"] = _num(row.get("local_dir1_size_usd"))
        res["dir2_net_usd"] = _num(row.get("local_dir2_net_usd"))
        res["dir2_size_usd"] = _num(row.get("local_dir2_size_usd"))
    else:
        size = _num(row.get("size_usd"))
        if size is None:
            size = _num(row.get("local_best_size_usd")) or _num(row.get("onchain_size_usd")) or 0.0
        res["dir1_net_usd"] = _num(row.get("local_best_net_usd"))
        res["dir1_size_usd"] = size
    if "local_partial_grid_reason" in row:
        res["partial_grid_reason"] = row["local_partial_grid_reason"]
    return res


def replay_on_decision(
    row: Dict[str, Any], m_abs: float, m_bps: float, min_net_profit_usd: float,
    hooked_policy: str = "pass", max_window_age_s: float = 0.0,
) -> Tuple[str, str]:
    """R20-LPON-FIX2: (decision, reason) the --local-prescreen on pipeline would give this row. It IS
    local_quote.prescreen_decide (same function, same parameters; holdout sampling off) so G3/G6 here cannot drift
    from the real rule."""
    from tools.shadow.local_quote import prescreen_decide
    dec, _holdout, _net, _margin, why = prescreen_decide(
        row_to_prescreen_result(row), is_hooked=bool(row.get("is_hooked")), hooked_policy=hooked_policy,
        min_net_profit_usd=min_net_profit_usd, m_abs_usd=m_abs, m_bps=m_bps, holdout_pct=0.0, rng=None,
        max_window_age_s=max_window_age_s,
    )
    return dec, why


def _decision_kind(dec: str, why: str, local_ok: bool) -> str:
    if dec == "pass":
        return "positive"
    if dec in ("drop", "holdout"):
        return "negative"
    if not local_ok:
        return "untrusted"
    for needle, kind in (("NO_DIRECTION_NET", "untrusted_no_net"), ("PARTIAL_GRID", "untrusted_partial_grid"),
                         ("NONFINITE_NET", "untrusted_nonfinite"), ("WINDOW_STALE", "untrusted_window_stale")):
        if needle in why:
            return kind
    return "untrusted_hooked" if why.startswith("HOOKED_V4_POLICY_PASS") else "untrusted"


def local_decision(
    row: Dict[str, Any], m_abs: float, m_bps: float, min_net_profit_usd: float,
    hooked_policy: str = "pass", max_window_age_s: float = 0.0,
) -> Tuple[bool, str]:
    """(pass, kind) under the REAL on-mode rule (replay_on_decision = local_quote.prescreen_decide). kind: 'positive'
    (a direction clears its own margin), 'negative' (would drop: no direction does, or a drop candidate),
    'untrusted' (local_ok False / hooked-pass -> PASS), 'untrusted_no_net', 'untrusted_partial_grid',
    'untrusted_nonfinite', 'untrusted_window_stale', 'untrusted_hooked'. NOTE (R20-LPON-FIX2): a drop candidate
    (UNSUPPORTED_V2_FACTORY / UNSUPPORTED_V3_VARIANT, hooked-V4 under policy drop) is a 'negative' here -- on mode drops it."""
    dec, why = replay_on_decision(row, m_abs, m_bps, min_net_profit_usd, hooked_policy, max_window_age_s)
    return dec in ("pass", "untrusted_pass"), _decision_kind(dec, why, bool(row.get("local_ok")))


CLEAN_BIAS_FLAG_BPS = 1.0  # R20-LQ2: a pool is listed as a constant-bias pool when |median leg error| > this


def is_clean_row(row: Dict[str, Any]) -> bool:
    """R20-LQ2: True only when BOTH later_same_block_swap_* flags are explicitly False (None / missing = unknown,
    not clean)."""
    return (row.get("later_same_block_swap_cheap") is False
            and row.get("later_same_block_swap_expensive") is False)


def _reclassify_unsupported_v3(rec: Dict[str, Any], variants: UnsupportedV3Variants) -> bool:
    """R20-LQ2 (analysis of OLD audit files only): a row whose cheap/expensive side failed to bootstrap with
    SLOT0_CALL_FAILED on a pool of the static unsupported-variant list is re-labelled as the reason the new
    pipeline would have produced. The list is the hand-maintained TOML, never derived from the failures."""
    if rec.get("local_ok"):
        return False
    reason = str(rec.get("local_reason") or "")
    if not reason.startswith("LOCAL_STATE_NOT_INITIALIZED:") or "SLOT0_CALL_FAILED" not in reason:
        return False
    side = reason.split(":")[1] if reason.count(":") >= 2 else ""
    if side not in ("cheap", "expensive"):
        return False
    pool = rec.get("pool_cheap" if side == "cheap" else "pool_expensive")
    if not variants.has_pool(pool):
        return False
    rec["local_reason_original"] = reason
    rec["local_reason"] = f"UNSUPPORTED_V3_VARIANT:{side}:{str(pool).lower()}"
    return True


def _leg_errors_bps(row: Dict[str, Any]) -> List[Tuple[str, float]]:
    """R20-LQ2: [(pool, local-vs-onchain error in bps)] for the two legs at the on-chain point, or [].
    leg1: e1 = L1/O1 - 1; leg2 (conditional on leg1): e2 = (L2/O2)/(L1/O1) - 1. Leg 1 runs on pool_cheap for
    direction 1 and on pool_expensive for direction 2."""
    if not (row.get("onchain_ok") and row.get("local_at_onchain_point_ok")):
        return []
    L1, O1 = _num(row.get("local_at_onchain_leg1_out")), _num(row.get("onchain_leg1_out"))
    L2, O2 = _num(row.get("local_at_onchain_leg2_out")), _num(row.get("onchain_leg2_out"))
    if not (L1 and O1 and L2 and O2) or L1 <= 0 or O1 <= 0 or O2 <= 0:
        return []
    d = row.get("onchain_direction")
    if d not in (1, 2):
        return []
    p_cheap, p_exp = row.get("pool_cheap"), row.get("pool_expensive")
    if not p_cheap or not p_exp:
        return []
    p1, p2 = (p_cheap, p_exp) if d == 1 else (p_exp, p_cheap)
    r1 = L1 / O1
    return [(str(p1).lower(), (r1 - 1.0) * 1e4), (str(p2).lower(), ((L2 / O2) / r1 - 1.0) * 1e4)]


def compute_pool_bias(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """R20-LQ2: per-pool constant-bias table. Each audited row contributes one error per leg to that leg's
    pool; per pool: rows, median, std. Computed on CLEAN rows when the file carries the later-swap flags (so
    same-block noise does not mask a constant offset), else on all rows. `flagged` = |median| > 1 bps."""
    has_flags = any(("later_same_block_swap_cheap" in r or "later_same_block_swap_expensive" in r) for r in rows)
    basis = "clean" if has_flags else "all"
    per_pool: Dict[str, List[float]] = {}
    for r in rows:
        if has_flags and not is_clean_row(r):
            continue
        for pool, e in _leg_errors_bps(r):
            per_pool.setdefault(pool, []).append(e)
    table = []
    for pool, vals in per_pool.items():
        med = statistics.median(vals)
        std = statistics.stdev(vals) if len(vals) > 1 else 0.0
        table.append({"pool": pool, "rows": len(vals), "median_bps": round(med, 4), "std_bps": round(std, 4)})
    table.sort(key=lambda t: -abs(t["median_bps"]))
    return {
        "basis": basis, "flag_threshold_bps": CLEAN_BIAS_FLAG_BPS, "pools_measured": len(table),
        "flagged": [t for t in table if abs(t["median_bps"]) > CLEAN_BIAS_FLAG_BPS],
        "pools": table,
    }


WINDOW_AGE_BUCKETS = (("<60s", 0.0, 60.0), ("60-300s", 60.0, 300.0), (">300s", 300.0, float("inf")))


def compute_window_age_strata(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """R20-LPON-FIX: Delta-gross error stratified by the age of the OLDER local tick window of the two legs
    (window_age_s_cheap / _expensive at estimate time). Rows without any window (V2/V2) go to "no_window". Clean rows
    only when the file carries the later-swap flags (same-block noise would otherwise swamp the age effect)."""
    has_flags = any(("later_same_block_swap_cheap" in r or "later_same_block_swap_expensive" in r) for r in rows)
    out: Dict[str, List[float]] = {name: [] for name, _lo, _hi in WINDOW_AGE_BUCKETS}
    out["no_window"] = []
    for r in rows:
        if not (r.get("local_ok") and r.get("onchain_ok")):
            continue
        if has_flags and not is_clean_row(r):
            continue
        d = _num(r.get("delta_gross_bps"))
        if d is None:
            continue
        ages = [a for a in (_num(r.get("window_age_s_cheap")), _num(r.get("window_age_s_expensive"))) if a is not None]
        if not ages:
            out["no_window"].append(d)
            continue
        age = max(ages)
        for name, lo, hi in WINDOW_AGE_BUCKETS:
            if lo <= age < hi:
                out[name].append(d)
                break
    table: Dict[str, Any] = {}
    for name, vals in out.items():
        pc = compute_percentiles(vals, [50.0, 99.0]) if vals else {}
        table[name] = {"rows": len(vals), "delta_bps_p50": _r(pc.get(50.0)), "delta_bps_p99": _r(pc.get(99.0)),
                       "delta_bps_max": _r(max(vals)) if vals else None}
    return {"basis": "clean" if has_flags else "all", "buckets": table}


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
    unsupported_v3: Optional[UnsupportedV3Variants] = None,
    hooked_policy: str = "pass",
    max_window_age_s: float = 0.0,
    async_quoting: Optional[bool] = None,
) -> Dict[str, Any]:
    """Reads local_audit.jsonl and computes stratified evaluation metrics.

    R20-LPON-FIX2: every row's pass/drop decision (G3 recall, G6 rate, decision_counts) is the one
    local_quote.prescreen_decide gives it with these parameters (m_abs, m_bps, min_net_profit_usd, hooked_policy,
    max_window_age_s). Rows lacking `local_partial_grid_reason` (older files) are treated as untrusted_pass and
    counted in partial_grid_info_missing_rows. `async_quoting=False` (session run_summary) makes the clean G2 N/A:
    the same-block later-swap flags are only meaningful under async quoting.

    R20-LQ2: G2 is judged on clean rows (see module docstring); `unsupported_v3` (optional, the static
    config/unsupported_v3_variants.toml) re-labels OLD rows that failed slot0 on a listed pool as
    UNSUPPORTED_V3_VARIANT so a pre-LQ2 file can be re-scored; G3 additionally reports n de-duplicated by
    (block, pool_cheap, pool_expensive).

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
    reclassified = 0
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
            if unsupported_v3 is not None and _reclassify_unsupported_v3(rec, unsupported_v3):
                reclassified += 1
            records_by_stratum["ALL"].append(rec)
            records_by_stratum["hooked" if rec.get("is_hooked") else "ex_hook"].append(rec)
            ptype = str(rec.get("pool_type") or "unknown").lower()
            records_by_stratum.setdefault(ptype, []).append(rec)

    strata_results: Dict[str, Any] = {}
    for stratum_name, recs in records_by_stratum.items():
        n_total = len(recs)
        delta_bps_vals: List[float] = []
        delta_usd_vals: List[float] = []
        clean_bps_vals: List[float] = []  # R20-LQ2: delta rows with no later same-block swap on either leg
        clean_usd_vals: List[float] = []
        flagged_dirty_rows = unknown_rows = 0
        pos_by_key: Dict[Tuple[Any, Any, Any], List[bool]] = {}  # R20-LQ2: (block, cheap, expensive) -> recalled?
        latency_vals: List[float] = []
        local_ok_rows = untrusted_rows = onchain_ok_rows = 0
        local_pass_count = 0
        on_rule_pass_count = 0  # R20-LPON-FIX2: rows the on-mode rule passes (G6 numerator)
        partial_grid_missing = 0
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
                if is_clean_row(r):
                    if dg_bps is not None:
                        clean_bps_vals.append(dg_bps)
                    if dg_usd is not None:
                        clean_usd_vals.append(dg_usd)
                elif r.get("later_same_block_swap_cheap") is True or r.get("later_same_block_swap_expensive") is True:
                    flagged_dirty_rows += 1
                else:
                    unknown_rows += 1

            dec_on, why_on = replay_on_decision(r, m_abs, m_bps, min_net_profit_usd, hooked_policy, max_window_age_s)
            passed = dec_on in ("pass", "untrusted_pass")  # the REAL on-mode decision
            kind = _decision_kind(dec_on, why_on, loc_ok)
            decision_counts[kind] = decision_counts.get(kind, 0) + 1
            on_rule_pass_count += passed
            local_pass_count += (passed or row_drop_cand)  # legacy reference: drop candidates counted as PASS
            if loc_ok and "local_partial_grid_reason" not in r:
                partial_grid_missing += 1

            onchain_net = _num(r.get("onchain_net_usd"))
            if row_drop_cand and onc_ok and onchain_net is not None and onchain_net >= POSITIVE_NET_USD:
                drop_cand_onchain_pos += 1
            if onc_ok and onchain_net is not None and onchain_net >= POSITIVE_NET_USD:
                pos_samples += 1
                pos_net_total += onchain_net
                blk = r.get("onchain_block", r.get("signal_block"))
                pos_by_key.setdefault((blk, r.get("pool_cheap"), r.get("pool_expensive")), []).append(bool(passed))
                if passed:
                    pos_recalled += 1
                    pos_net_recalled += onchain_net
                    if kind == "positive":
                        pos_recalled_by_local += 1

        bps99 = _pct(delta_bps_vals, 99.0)  # all rows: reference only (R20-LQ2)
        usd99 = _pct(delta_usd_vals, 99.0)
        clean_bps99 = _pct(clean_bps_vals, 99.0)
        clean_usd99 = _pct(clean_usd_vals, 99.0)
        lat99 = _pct(latency_vals, 99.0)
        # R20-LQ2: positives de-duplicated by (block, pool pair); a key counts as recalled only if EVERY row of it was
        dedup_n = len(pos_by_key)
        dedup_k = sum(1 for v in pos_by_key.values() if all(v))
        recall_dedup = (dedup_k / dedup_n) if dedup_n else None
        wilson_dedup = compute_wilson_lower_bound(dedup_k, dedup_n) if dedup_n else None
        pass_rate = (local_pass_count / n_total) if n_total else None
        recall = (pos_recalled / pos_samples) if pos_samples else None
        wilson = compute_wilson_lower_bound(pos_recalled, pos_samples) if pos_samples else None

        # R20-LQ2: the verdict-driving G2 is the CLEAN one; the all-rows one is kept for reference
        g2 = None if clean_bps99 is None or clean_usd99 is None else (clean_bps99 <= 3.0 and clean_usd99 <= 0.03)
        if async_quoting is False:  # R20-LPON-FIX2: later-swap flags are not trustworthy under synchronous quoting
            g2 = None
        g2_full = None if bps99 is None or usd99 is None else (bps99 <= 3.0 and usd99 <= 0.03)
        g3 = None if not pos_samples else (recall >= 0.95 and wilson >= 0.90)
        # R20-LPON-FIX: G6 is judged AFTER the drop candidates are dropped (--local-prescreen on drops them); the old
        # "drop candidates count as PASS" rate is kept as the reference `g6_legacy_pass_rate_pass`.
        # R20-LPON-FIX2: G6 numerator = rows the real on-mode decision passes (hooked-V4 rows only count as dropped under
        # --hooked-policy drop; untrusted_pass of every kind incl. PARTIAL_GRID counts as passed)
        pass_rate_dropped = (on_rule_pass_count / n_total) if n_total else None
        g6 = None if pass_rate_dropped is None else (pass_rate_dropped <= 0.08)
        g6_legacy = None if pass_rate is None else (pass_rate <= 0.08)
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

        holdout_all = [r for r in recs if r.get("decision") == "holdout" or r.get("holdout") is True]

        def _chain_net_ge(r: Dict[str, Any], thr_usd: float) -> bool:
            return bool(r.get("onchain_ok")) and _num(r.get("onchain_net_usd")) is not None \
                and _num(r.get("onchain_net_usd")) >= thr_usd

        # R20-LPON-FIX: the false-drop rate that judges the local-net rule uses ONLY holdouts that were dropped
        # for their local net (local_reason == "OK", and, when the row says why, a LOCAL_NET_BELOW_THRESHOLD
        # reason). Holdouts of deterministic drop classes (unsupported factory / variant, hooked-V4 policy ...)
        # say nothing about the margin rule; they stay in the all-holdouts basis below.
        holdout_recs = [
            r for r in holdout_all
            if str(r.get("local_reason") or "") == "OK"
            and ("LOCAL_NET_BELOW_THRESHOLD" in str(r.get("decision_reason") or "LOCAL_NET_BELOW_THRESHOLD"))
        ]
        n_holdout_total = len(holdout_recs)
        k_false_drop = sum(1 for r in holdout_recs if _chain_net_ge(r, POSITIVE_NET_USD))
        false_drop_rate = (k_false_drop / n_holdout_total) if n_holdout_total > 0 else None
        fd_wilson_lower, fd_wilson_upper = compute_wilson_interval(k_false_drop, n_holdout_total) if n_holdout_total > 0 else (None, None)
        # (a) all holdouts, same >= $0.10 criterion
        n_ho_all = len(holdout_all)
        k_ho_all = sum(1 for r in holdout_all if _chain_net_ge(r, POSITIVE_NET_USD))
        ho_all_lo, ho_all_hi = compute_wilson_interval(k_ho_all, n_ho_all) if n_ho_all > 0 else (None, None)
        # (b) leak basis: local-net holdouts whose on-chain net is >= the trading threshold (min_net_profit_usd)
        leak_recs = [r for r in holdout_recs if _chain_net_ge(r, min_net_profit_usd)]
        k_leak = len(leak_recs)
        leak_lo, leak_hi = compute_wilson_interval(k_leak, n_holdout_total) if n_holdout_total > 0 else (None, None)
        leak_net_sum = sum(_num(r.get("onchain_net_usd")) or 0.0 for r in leak_recs)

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
            "pass_rate_if_drop_candidates_dropped": _r(pass_rate_dropped),  # = the on-mode-rule rate (R20-LPON-FIX2)
            "pass_rate_on_rule": _r(pass_rate_dropped),
            "on_rule_pass_count": on_rule_pass_count,
            "partial_grid_info_missing_rows": partial_grid_missing,
            "delta_gross_sample_count": len(delta_bps_vals),
            "delta_gross_bps_p50": _r(bps.get(50.0)),
            "delta_gross_bps_p90": _r(bps.get(90.0)),
            "delta_gross_bps_p99": _r(bps99),
            "delta_gross_usd_p99": _r(usd99),
            # R20-LQ2: clean-row G2 basis (rows with neither leg followed by a same-block swap)
            "delta_gross_clean_sample_count": len(clean_bps_vals),
            "delta_gross_clean_bps_p99": _r(clean_bps99),
            "delta_gross_clean_usd_p99": _r(clean_usd99),
            "delta_rows_with_later_same_block_swap": flagged_dirty_rows,
            "delta_rows_later_swap_unknown": unknown_rows,
            "g2_full_sample_pass": g2_full,
            "pos_samples_n": pos_samples,
            "pos_recalled_k": pos_recalled,
            "pos_recalled_by_local_trusted_k": pos_recalled_by_local,
            "recall": _r(recall),
            "value_weighted_recall": _r(pos_net_recalled / pos_net_total) if pos_net_total > 0 else None,
            "wilson_95_lower": _r(wilson),
            # R20-LQ2: G3 on positives de-duplicated by (block, pool_cheap, pool_expensive), shown beside the row-level one
            "pos_samples_dedup_n": dedup_n,
            "pos_recalled_dedup_k": dedup_k,
            "recall_dedup": _r(recall_dedup),
            "wilson_95_lower_dedup": _r(wilson_dedup),
            "pass_rate": _r(pass_rate),
            "local_pass_count": local_pass_count,
            "latency_ms_p50": _r(lat.get(50.0)),
            "latency_ms_p99": _r(lat99),
            "g2_delta_gross_pass": g2,
            "g3_recall_pass": g3,
            "g6_pass_rate_pass": g6,  # R20-LPON-FIX: on the drop-candidates-dropped rate (pass_rate_if_drop_candidates_dropped)
            "g6_legacy_pass_rate_pass": g6_legacy,  # reference: drop candidates counted as PASS (pre-R20-LPON-FIX rule)
            "g6_if_drop_candidates_dropped_pass": g6,  # kept (R20-LQ2 key), same value as g6_pass_rate_pass
            "g7_latency_pass": g7,
            "verdict": verdict,
            "on_mode": {
                "n_pass": n_pass,
                "n_holdout": n_holdout,
                "n_drop_sampled": n_drop_sampled,
                "est_total_drops": round(est_total_drops, 1),
                "est_total_signals": round(est_total_signals, 1),
                "pass_rate": _r(on_pass_rate),
                # R20-LPON-FIX: PRIMARY false-drop judgement = local-net-bucket holdouts, on-chain net >= $0.10
                "holdout_primary_basis": "local_net_bucket(local_reason==OK), onchain_net>=0.10",
                "holdout_samples_n": n_holdout_total,
                "holdout_false_drop_k": k_false_drop,
                "holdout_false_drop_rate": _r(false_drop_rate),
                "holdout_wilson_95_lower": _r(fd_wilson_lower),
                "holdout_wilson_95_upper": _r(fd_wilson_upper),
                # (a) all holdouts, same criterion
                "holdout_all_samples_n": n_ho_all,
                "holdout_all_false_drop_k": k_ho_all,
                "holdout_all_false_drop_rate": _r((k_ho_all / n_ho_all) if n_ho_all else None),
                "holdout_all_wilson_95_lower": _r(ho_all_lo),
                "holdout_all_wilson_95_upper": _r(ho_all_hi),
                # (b) leak basis: local-net holdouts with on-chain net >= min_net_profit_usd
                "holdout_leak_threshold_usd": min_net_profit_usd,
                "holdout_leak_k": k_leak,
                "holdout_leak_rate": _r((k_leak / n_holdout_total) if n_holdout_total else None),
                "holdout_leak_wilson_95_lower": _r(leak_lo),
                "holdout_leak_wilson_95_upper": _r(leak_hi),
                "holdout_leak_net_usd_sum": _r(leak_net_sum),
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
        "reclassified_unsupported_v3_rows": reclassified,
        "hooked_policy": hooked_policy,
        "max_window_age_s": max_window_age_s,
        "async_quoting": async_quoting,
        "g2_clean_basis_valid": async_quoting is not False,
        "partial_grid_info_missing_rows": strata_results["ALL"]["partial_grid_info_missing_rows"],
        "pool_bias": compute_pool_bias(records_by_stratum["ALL"]),
        "window_age_strata": compute_window_age_strata(records_by_stratum["ALL"]),
        "strata": strata_results,
    }


def _fmt(v: Optional[float], spec: str) -> str:
    return "N/A" if v is None else format(v, spec)


def _min_net_registration_lines(reg: Optional[Dict[str, Any]]) -> List[str]:
    """R20-S8: markdown lines for the threshold registration note / mismatch alarm."""
    if not reg:
        return []
    out = [f"- **阈值登记 (R20-S8)**: {reg.get('note')}"]
    if reg.get("warning"):
        out.append(f"- **WARNING (R20-S8)**: {reg['warning']}")
    return out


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
    ] + _min_net_registration_lines(report_data.get("min_net_profit_registration")) + [
        "",
        f"- **判定规则 (R20-LPON-FIX2)**: 每行的放行/丢弃就是 `local_quote.prescreen_decide` 对该行给出的决策 "
        f"(同一函数、同一参数；hooked 策略 = `{report_data.get('hooked_policy', 'pass')}`，"
        f"窗口年龄上限 = {report_data.get('max_window_age_s', 0.0):g}s)，G3 召回与 G6 放行率都按它计，"
        "与 `--local-prescreen on` 的真实规则一致。",
    ] + ([
        f"- **部分网格信息缺失**: {report_data['partial_grid_info_missing_rows']} 个 local_ok 行没有 `local_partial_grid_reason` "
        "(旧文件)，按 untrusted_pass 处理 (偏保守，放行率偏高)。",
    ] if report_data.get("partial_grid_info_missing_rows") else []) + ([
        "- **G2 clean 口径 N/A**: 会话 run_summary 显示 async_quoting=false；同块后续 swap 标记与 clean 口径只在 async 报价下可信。",
    ] if report_data.get("async_quoting") is False else []) + [
        "",
        "## 1. 门槛判定标准 (Gate Thresholds)",
        "",
        "| 门槛 | 指标 | 要求 |",
        "|---|---|---|",
        "| **G2** | 毛利误差 \\|Δgross\\| (仅 local_ok 且链上 ok 且同 (dir,size) 点可得的行)；**R20-LQ2: 判定只用 clean 行 = 两腿池在信号块内均无后续 swap**；全量口径 p99 仅作参考；无 clean 行 (如旧文件无该字段) = N/A，不算通过；**注意: 同步报价路径下 clean 口径偏宽，仅 async 报价下可信；会话 run_summary 的 async_quoting=false 时 G2 clean 判 N/A** (审计行写入时阻塞的 eth_call 期间没有新日志进来，later 标记基本全是 False)，应在 async_quoting 会话上解读 | clean p99 ≤ 3.0 bps 且 clean p99 ≤ $0.03 |",
        "| **G3** | 链上净利 ≥ $0.10 召回率 | Recall ≥ 95.0%，Wilson 95% 下界 ≥ 90.0% |",
        "| **G6** | 放行率 (分母 = 全部审计行，不可信计放行；**R20-LPON-FIX 口径变更: 丢弃候选 (UNSUPPORTED_V2_FACTORY / V4_HOOKS_NONZERO / UNSUPPORTED_V3_VARIANT) 判 drop 后计算**，on 模式本来就丢弃它们；旧口径 (候选计放行) 作参考并列) | Pass Rate ≤ 8.0% |",
        "| **G7** | 本地估算耗时 (仅 local_ok 行) | p99 ≤ 5.0 ms |",
        f"| **样本量** | 正样本不足规则 | 链上净利 ≥ $0.10 样本数 n < {MIN_POSITIVE_SAMPLES} 不下结论 (`INSUFFICIENT_SAMPLES`) |",
        "",
        "## 2. 各层统计与判定结果 (Stratified Results)",
        "",
        "| 分层 | 行数 | local_ok | 不可信 | 链上ok | Δ样本(全量) | Δgross p50 (bps) | 全量 p99 (bps, 参考) | clean 样本 | **G2 clean p99 (bps)** | clean p99 ($) | 正样本 n | 召回率 | Wilson下界 | 放行率 | 耗时 p99 (ms) | 裁决 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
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
            f"{s['delta_gross_clean_sample_count']} | {_fmt(s['delta_gross_clean_bps_p99'], '.2f')} | "
            f"{_fmt(s['delta_gross_clean_usd_p99'], '.4f')} | {n_pos} | {recall_str} | {wilson_str} | {pass_str} | "
            f"{_fmt(s['latency_ms_p99'], '.2f')} | **{s['verdict']}** |"
        )

    if report_data.get("is_on_mode"):
        lines.extend([
            "",
            "## 3. 在线预筛模式统计 (On-Mode Prescreen Analysis)",
            "",
            "**主判据 (R20-LPON-FIX)**: 误滤率只用 local_net 桶 (local_reason == OK，因本地净利低于阈值而被丢弃) 的 holdout，"
            "误滤 = 链上净利 ≥ $0.10；下表“全部 holdout”与“漏利”两个口径并列仅作参考。",
            "",
            "| 分层 | pass 行数 | holdout 行数 | drop 抽样行 | 估计总信号 | 估计放行率 | **主: local_net holdout 样本** | 链上净利≥$0.10 (误滤) | **主: 误滤率** | Wilson 95% 置信区间 |",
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
        lines.extend([
            "",
            "| 分层 | (a) 全部 holdout n | (a) 链上净利≥$0.10 | (a) 误滤率 | (a) Wilson 95% | (b) 漏利: local_net holdout 链上净利≥阈值 k | (b) 漏利率 | (b) Wilson 95% | (b) 漏利净利合计 ($) |",
            "|---|---|---|---|---|---|---|---|---|",
        ])
        for key in ordered_keys:
            if key not in strata:
                continue
            om = strata[key].get("on_mode", {})

            def _pc(v: Optional[float]) -> str:
                return "N/A" if v is None else f"{v * 100:.2f}%"

            def _ci(lo: Optional[float], hi: Optional[float]) -> str:
                return "N/A" if lo is None else f"[{lo * 100:.1f}%, {hi * 100:.1f}%]"

            lines.append(
                f"| `{key}` | {om['holdout_all_samples_n']} | {om['holdout_all_false_drop_k']} | "
                f"{_pc(om['holdout_all_false_drop_rate'])} | "
                f"{_ci(om['holdout_all_wilson_95_lower'], om['holdout_all_wilson_95_upper'])} | "
                f"{om['holdout_leak_k']} | {_pc(om['holdout_leak_rate'])} | "
                f"{_ci(om['holdout_leak_wilson_95_lower'], om['holdout_leak_wilson_95_upper'])} | "
                f"{_fmt(om['holdout_leak_net_usd_sum'], '.4f')} |"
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
    # R20-LQ2: G3 de-duplicated positives, G6 if-dropped, constant-bias pools
    lines.extend([
        "",
        f"## {int(sec4) + 1}. 召回去重口径与放行率若丢弃 (R20-LQ2)",
        "",
        "G3 正样本 n 并列给出“按 (block, pool_cheap, pool_expensive) 去重”的口径 (一个 key 仅当其全部行都被放行才算召回)；"
        "**G6 判定口径 (R20-LPON-FIX)**: 丢弃候选 (含 `UNSUPPORTED_V3_VARIANT`) 判 drop 后的放行率 ≤ 8%；旧口径 (候选计放行) 作参考。",
        "",
        "| 分层 | 正样本 n (行) | 召回 | 正样本 n (去重) | 召回 (去重) | Wilson下界 (去重) | 放行率(丢弃候选后, G6 判定) | G6 ≤8% | 旧口径放行率 | 旧口径 ≤8% (参考) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ])
    for key in ordered_keys:
        if key not in strata:
            continue
        s = strata[key]
        rd = "N/A" if s["recall_dedup"] is None else f"{s['recall_dedup'] * 100:.1f}% ({s['pos_recalled_dedup_k']}/{s['pos_samples_dedup_n']})"
        wd = "N/A" if s["wilson_95_lower_dedup"] is None else f"{s['wilson_95_lower_dedup'] * 100:.1f}%"
        rr = "N/A" if s["recall"] is None else f"{s['recall'] * 100:.1f}% ({s['pos_recalled_k']}/{s['pos_samples_n']})"
        alt_v = s.get("pass_rate_if_drop_candidates_dropped")
        alt = "N/A" if alt_v is None else f"{alt_v * 100:.2f}%"
        ok8 = {True: "是", False: "否", None: "N/A"}[s.get("g6_pass_rate_pass")]
        old_rate = "N/A" if s["pass_rate"] is None else f"{s['pass_rate'] * 100:.2f}%"
        old8 = {True: "是", False: "否", None: "N/A"}[s.get("g6_legacy_pass_rate_pass")]
        lines.append(f"| `{key}` | {s['pos_samples_n']} | {rr} | {s['pos_samples_dedup_n']} | {rd} | {wd} | {alt} | {ok8} | {old_rate} | {old8} |")
    pb = report_data.get("pool_bias") or {}
    lines.extend([
        "",
        f"## {int(sec4) + 2}. 按池恒定偏差 (R20-LQ2；每腿本地/链上输出误差，口径={pb.get('basis', 'N/A')})",
        "",
        f"基准 `{pb.get('basis', 'N/A')}`: clean = 仅用两腿均无同块后续 swap 的行；all = 文件无该字段，用全部行。"
        f"测得 {pb.get('pools_measured', 0)} 个池，|中位数| > {CLEAN_BIAS_FLAG_BPS:g} bps 的池 {len(pb.get('flagged', []))} 个"
        "(leg1: L1/O1-1；leg2: (L2/O2)/(L1/O1)-1)。",
        "",
        "| 池 | 行数 | 中位数 (bps) | std (bps) |",
        "|---|---|---|---|",
    ])
    for t in pb.get("flagged", [])[:50]:
        lines.append(f"| `{t['pool']}` | {t['rows']} | {t['median_bps']:.2f} | {t['std_bps']:.2f} |")
    if not pb.get("flagged"):
        lines.append("| - | - | - | - |")
    wa = report_data.get("window_age_strata") or {}
    lines.extend([
        "",
        f"## {int(sec4) + 3}. 窗口年龄分层的 Δgross 误差 (R20-LPON-FIX；基准={wa.get('basis', 'N/A')})",
        "",
        "按两腿中较老的 tick 窗口年龄 (window_age_s) 分层；V2/V2 无窗口单列。clean = 仅用无同块后续 swap 的行。",
        "",
        "| 窗口年龄 | 行数 | Δgross p50 (bps) | p99 (bps) | max (bps) |",
        "|---|---|---|---|---|",
    ])
    for name, b in (wa.get("buckets") or {}).items():
        lines.append(f"| {name} | {b['rows']} | {_fmt(b['delta_bps_p50'], '.2f')} | {_fmt(b['delta_bps_p99'], '.2f')} | {_fmt(b['delta_bps_max'], '.2f')} |")
    if report_data.get("reclassified_unsupported_v3_rows"):
        lines.extend(["", f"注: {report_data['reclassified_unsupported_v3_rows']} 行旧审计行 (SLOT0_CALL_FAILED) 按 "
                      "config/unsupported_v3_variants.toml 重标为 `UNSUPPORTED_V3_VARIANT`。"])
    return "\n".join(lines) + "\n"


def _read_async_quoting(path: Path) -> Optional[bool]:
    """R20-LPON-FIX2: async_quoting of the session that wrote the audit file (None = unknown / no run_summary)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    cfg = ((data.get("local_prescreen") or {}).get("config") or {}) if isinstance(data, dict) else {}
    v = cfg.get("async_quoting", data.get("async_quoting") if isinstance(data, dict) else None)
    return v if isinstance(v, bool) else None


def _resolve_min_net_profit_for_audit(run_summary_path: Path, cli_value: Optional[float]) -> Dict[str, Any]:
    """R20-S8: threshold = explicit CLI value > run_summary.json's registered value > None (-> 0.0). Mismatch between
    the two is returned as `warning` (the CLI value is used)."""
    from tools.shadow.sensitivity import resolve_min_net_profit
    rs = None
    try:
        data = json.loads(Path(run_summary_path).read_text(encoding="utf-8"))
        rs = data if isinstance(data, dict) else None
    except (OSError, ValueError):
        rs = None
    return resolve_min_net_profit(rs, cli_value)


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze local_audit.jsonl and evaluate readiness gates.")
    parser.add_argument("audit_file", type=Path, nargs="?", default=Path("local_audit.jsonl"),
                        help="Path to local_audit.jsonl (default: local_audit.jsonl)")
    parser.add_argument("--m-abs", type=float, default=0.02,
                        help="Additive margin absolute USD value; R20-LPON-FIX2: default 0.02 = the --local-prescreen on "
                             "default, pass the SAME value the on session uses (default: 0.02)")
    parser.add_argument("--m-bps", type=float, default=5.0,
                        help="Additive margin bps value; default 5.0 = the on-mode default (default: 5.0)")
    parser.add_argument("--min-net-profit-usd", type=float, default=None,
                        help="Baseline min net profit USD threshold. R20-S8: default = the value the session registered "
                             "in its run_summary.json (top-level min_net_profit_usd / local_prescreen.config), else 0.0. "
                             "An explicit value wins; a disagreement with run_summary is reported as a warning "
                             "(use the on session's value)")
    parser.add_argument("--hooked-policy", choices=["pass", "drop"], default="pass",
                        help="R20-LPON-FIX2: hooked-V4 policy of the on session being predicted (--prescreen-hooked-v4). "
                             "With 'pass' (default) V4_HOOKS_NONZERO rows are NOT counted as dropped in G6/G3.")
    parser.add_argument("--max-window-age-s", type=float, default=0.0,
                        help="R20-LPON-FIX2: --prescreen-max-window-age-s of the on session (0 = no limit): a row whose "
                             "older window exceeds it is replayed as untrusted_pass (WINDOW_STALE).")
    parser.add_argument("--run-summary", type=Path, default=None,
                        help="R20-LPON-FIX2: the session's run_summary.json (default: <audit dir>/run_summary.json when "
                             "present). Its local_prescreen.config.async_quoting=false makes the clean G2 N/A "
                             "(same-block later-swap flags are only trustworthy under async quoting).")
    parser.add_argument("--total-signals", type=int, default=None,
                        help="Optional: stats.signals_detected of the session, to report the audited fraction")
    parser.add_argument("--unsupported-v3-config", type=Path, nargs="?", const=None, default=False,
                        help="R20-LQ2: re-label OLD rows (LOCAL_STATE_NOT_INITIALIZED:..SLOT0_CALL_FAILED) of pools in "
                             "config/unsupported_v3_variants.toml as UNSUPPORTED_V3_VARIANT. Without a value uses the "
                             "default config path. Omit the flag to analyse the file as recorded.")
    parser.add_argument("--out-md", type=Path, default=None,
                        help="Path to write Markdown analysis report")
    parser.add_argument("--out-json", type=Path, default=None,
                        help="Path to write JSON analysis results")

    args = parser.parse_args()

    try:
        variants = None if args.unsupported_v3_config is False else load_unsupported_v3_variants(args.unsupported_v3_config)
        rs_path = args.run_summary or (args.audit_file.parent / "run_summary.json")
        async_q = _read_async_quoting(rs_path)
        thr_info = _resolve_min_net_profit_for_audit(rs_path, args.min_net_profit_usd)
        if thr_info["warning"]:
            sys.stderr.write(f"[R20-S8] WARNING: {thr_info['warning']}\n")
        report_data = parse_audit_file(
            file_path=args.audit_file,
            m_abs=args.m_abs,
            m_bps=args.m_bps,
            min_net_profit_usd=thr_info["threshold_usd"] if thr_info["threshold_usd"] is not None else 0.0,
            total_signals=args.total_signals,
            unsupported_v3=variants,
            hooked_policy=args.hooked_policy,
            max_window_age_s=args.max_window_age_s,
            async_quoting=async_q,
        )
        report_data["min_net_profit_registration"] = thr_info  # R20-S8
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
