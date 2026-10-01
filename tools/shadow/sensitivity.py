#!/usr/bin/env python3
"""
tools/shadow/sensitivity.py -- R18-C5 offline (ZERO RPC) submit-latency
sensitivity tool.

Every WIN/LOSE/TIE verdict tools/shadow/pipeline.py's in-process
reconciliation writes is conditioned on ONE assumed --submit-latency-ms
value baked in at run time (see pipeline.SUBMIT_LATENCY_MS_OHIO_DEFAULT /
ClosingWatch.planned_submit_at_utc). Re-running the whole shadow session
against a different latency assumption would cost the exact RPC budget this
R18 package exists to conserve -- this tool instead RE-DERIVES the verdict
for every already-recorded order under a NEW submit-latency assumption,
entirely from what a run already wrote to disk:

  - shadow_orders.jsonl (+ rotated siblings): quote_completed_at_utc,
    lag_blocks_at_quote, tax_status, fee_status, venue_cheap/venue_expensive
    -- everything needed to bucket and to recompute planned_submit_at_utc.
  - <stem>.live_reconcile.jsonl: the ALREADY-OBSERVED closing_block_number
    for each order's ClosingWatch (or STILL_OPEN if none was ever observed
    -- unresolvable at ANY latency assumption, not just this run's own).
  - block_arrivals.jsonl: this process's own first-observed arrival time
    for every block it ever saw, from EACH clock independently (see
    pipeline.BlockLocalTimeTable) -- replayed into a fresh
    BlockLocalTimeTable to answer "which block would a tx submitted at
    planned_submit_at_utc_NEW have landed in?" exactly the way the live
    pipeline itself would have, with zero further RPC.

Verdict recomputation is IDENTICAL to pipeline.SignalPipeline._judge_closing_verdict:
    closing_block > estimated_submit_block  -> WIN
    closing_block < estimated_submit_block  -> LOSE
    closing_block == estimated_submit_block -> TIE
    no arrival recorded >= planned_submit_at_utc_NEW -> INDETERMINATE (never
        guessed at -- this run's own block-arrival table simply does not
        cover that far into hypothetical future time)
    closing_block_number is None (order's own verdict was STILL_OPEN)
        -> STILL_OPEN at every latency (no closing event was ever observed
        at all, independent of submit-latency assumption)

Per-order AND per-event tallies (the latter reusing
pipeline.aggregate_closing_verdicts_by_event, per dispatch C5), each
bucketed by lag_blocks_at_quote (0 / 1-2 / >2), tax_status, fee_status, and
pool_type (sorted (venue_cheap, venue_expensive) pair).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.pipeline import BlockLocalTimeTable, aggregate_closing_verdicts_by_event  # noqa: E402
from tools.shadow.shadow_order import read_shadow_orders  # noqa: E402

DEFAULT_SUBMIT_LATENCIES_MS = (12.0, 30.0, 60.0, 100.0, 250.0)


def lag_bucket(lag_blocks: Optional[int]) -> str:
    if lag_blocks is None:
        return "UNKNOWN"
    if lag_blocks < 0:
        # R20-S3FIX: a negative lag (feed head behind the signal's own block)
        # is a measurement artifact, not ">2" -- own bucket, never valid.
        return "negative"
    if lag_blocks == 0:
        return "0"
    if 1 <= lag_blocks <= 2:
        return "1-2"
    return ">2"


def pool_type_bucket(order: Dict[str, Any]) -> str:
    venues = sorted([order.get("venue_cheap") or "unknown", order.get("venue_expensive") or "unknown"])
    return "-".join(venues)


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def _peek_first_record(paths: List[Path]) -> Optional[Dict[str, Any]]:
    """R20-DISCOVER: Reads the first parseable JSON object line across a base file
    and any of its rotated siblings, returning None if all files are empty or unparseable."""
    for path in paths:
        if not path.exists():
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict):
                            return obj
                    except json.JSONDecodeError:
                        continue
        except OSError:
            continue
    return None


def _is_shadow_order_record(rec: Dict[str, Any]) -> bool:
    """R20-DISCOVER: Validates whether a parsed JSON record is a ShadowOrder.
    Order qualification strictly checks that schema_version starts with 'r16-shadow0/'.
    Evaluates schema_version first: if matched, returns True immediately, avoiding
    false exclusions if ShadowOrder gains new fields in the future.
    All non-matching records are rejected (fallbacks on order_id or field heuristics removed)."""
    if not isinstance(rec, dict):
        return False

    schema_ver = str(rec.get("schema_version") or "")
    if schema_ver.startswith("r16-shadow0/"):
        return True

    non_order_feature_keys = {
        "elapsed_s", "stats", "decode_ok", "rpc_class", "decoded_selector",
        "decode_mismatches", "sampled", "dry_run_request",
    }
    if any(k in rec for k in non_order_feature_keys):
        return False

    return False


def discover_run_files(run_dir: Path) -> Dict[str, Any]:
    """
    Locates every file this tool consumes from a run directory, by the
    naming conventions tools/shadow/runner.py and tools/shadow/replay.py
    both actually use -- never assumes a single fixed shadow_orders.jsonl
    name (a caller may have passed --out anything).
    """
    all_jsonl = sorted(run_dir.glob("*.jsonl"))
    closing_files = [p for p in all_jsonl if p.name.endswith(".live_reconcile.jsonl")]
    block_arrivals_files = [p for p in all_jsonl if p.name == "block_arrivals.jsonl" or p.name.endswith(".block_arrivals.jsonl")]
    # R20-DISCOVER: standard runner/harness sidecar files (never orders, not unexpected)
    infrastructure_suffixes = (
        ".live_reconcile.jsonl", "ru_meter.jsonl", "block_arrivals.jsonl", ".block_arrivals.jsonl",
        "feed_offset_check.jsonl", "dropped_signals.jsonl", "dropped_big_signals.jsonl", "signals.jsonl",
    )
    # R20-DISCOVER: non-order JSONL files in run_dir that must be excluded and logged in skipped_non_order_files
    excluded_suffixes = (
        "stats_snapshots.jsonl", "arbplan_verify.jsonl", "governor_audit.jsonl",
    )
    non_order_blacklist_suffixes = excluded_suffixes

    skipped_non_order_files: List[str] = []
    order_base_candidates: List[Path] = []
    for p in all_jsonl:
        if any(p.name.endswith(suf) for suf in excluded_suffixes):
            skipped_non_order_files.append(p.name)
            continue
        if any(p.name.endswith(suf) for suf in infrastructure_suffixes) or "signals" in p.name:
            continue
        order_base_candidates.append(p)

    # A rotated shadow-orders sibling looks like "<base>.jsonl.<unix_ts>.jsonl"
    # -- read_shadow_orders(base_path) already globs those itself given the
    # BASE path, so only keep base-looking names (not already a rotated
    # sibling of another candidate) to avoid double-counting.
    candidate_bases = [p for p in order_base_candidates if not any(
        p.name.startswith(other.name + ".") and p != other for other in order_base_candidates
    )]

    # R20-DISCOVER: content-level validation fallback on each candidate base (and its rotated siblings).
    order_bases: List[Path] = []
    for base in candidate_bases:
        siblings = sorted(p for p in order_base_candidates if p == base or p.name.startswith(base.name + "."))
        first_rec = _peek_first_record(siblings)
        if first_rec is not None and _is_shadow_order_record(first_rec):
            order_bases.append(base)
        else:
            skipped_non_order_files.append(base.name)

    return {
        "order_bases": order_bases,
        "closing_file": closing_files[0] if closing_files else None,
        "block_arrivals_file": block_arrivals_files[0] if block_arrivals_files else None,
        "skipped_non_order_files": sorted(list(set(skipped_non_order_files))),
    }


def load_block_time_table(block_arrivals_path: Optional[Path]) -> BlockLocalTimeTable:
    """R20-FIX (verdict-consistency): BlockLocalTimeTable.record() prunes
    down to its `prune_keep_recent` most-recent (by block number) entries
    once the table exceeds 2x that count -- correct and necessary for
    pipeline.SignalPipeline's live, multi-hour, memory-bounded process, but
    catastrophic here: this loader replays a run's ENTIRE block_arrivals.jsonl
    (every block the run ever saw, hours' worth) into a table built with the
    class's default prune_keep_recent=20000 in one shot. Any run with more
    than ~40000 distinct blocks (a 2h+ run at ~10 blocks/s on RH chain, e.g.
    the 2026-09-28 S1 session's ~49000 blocks) blows straight through that
    threshold mid-replay and silently discards every block before the last
    ~20000 -- so estimate_submit_block() for an order from earlier in the
    run finds no table entry anywhere near its actual planned_submit_at_utc
    and instead returns the SMALLEST surviving (and wildly later) block
    number, fabricating a false LOSE/TIE for what pipeline.py's live,
    incrementally-built (and correctly un-pruned-at-the-time) table judged a
    true WIN. Confirmed root cause of the 2026-09-28 S1 rejudge divergence
    (250/453 closing verdicts flipped, all live-better -- see
    tools/test_shadow_sensitivity.py's regression test and
    /Users/bendu/work/mev-bot-artifacts/competitors/20260929/ for the
    worked examples). Fix: size this OFFLINE, one-shot table to the run's
    own distinct block count (never a fixed live-process budget), so
    record()'s prune() trigger is mathematically unreachable here."""
    records = _read_jsonl(block_arrivals_path) if block_arrivals_path else []
    distinct_blocks = {
        int(rec["block_number"]) for rec in records
        if rec.get("block_number") is not None and rec.get("arrival_utc") is not None
    }
    # +1 for headroom, floored at the class default so tiny runs are unaffected.
    prune_keep_recent = max(len(distinct_blocks) + 1, 20000)
    table = BlockLocalTimeTable(prune_keep_recent=prune_keep_recent)
    for rec in records:
        block_number, source, arrival_utc = rec.get("block_number"), rec.get("source"), rec.get("arrival_utc")
        if block_number is None or arrival_utc is None:
            continue
        table.record(int(block_number), float(arrival_utc), source=source or "logs")
    return table


def _closing_join_key(rec: Dict[str, Any]) -> Tuple[Any, Any, Any, Any]:
    return (rec.get("pool_cheap"), rec.get("pool_expensive"), rec.get("target_block"), rec.get("detected_at_utc"))


def load_run_data(run_dir: Path) -> Dict[str, Any]:
    files = discover_run_files(run_dir)
    orders: List[Dict[str, Any]] = []
    for base in files["order_bases"]:
        orders.extend(read_shadow_orders(base))
    closing_records = _read_jsonl(files["closing_file"]) if files["closing_file"] else []
    closing_by_key = {_closing_join_key(r): r for r in closing_records}
    block_time_table = load_block_time_table(files["block_arrivals_file"])

    joined: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]] = []
    unmatched = 0
    for order in orders:
        key = (order.get("pool_cheap"), order.get("pool_expensive"), order.get("target_block"), order.get("detected_at_utc"))
        closing = closing_by_key.get(key)
        if closing is None:
            unmatched += 1
        joined.append((order, closing))

    return {
        "orders": orders,
        "closing_records": closing_records,
        "joined": joined,
        "unmatched_orders": unmatched,
        "block_time_table": block_time_table,
        "files": {k: (str(v) if isinstance(v, Path) else [str(x) for x in v] if isinstance(v, list) else v)
                  for k, v in files.items()},
    }


# ---------------------------------------------------------------------------
# R20-S8: the min-net-profit threshold (--min-net-profit-usd) as a PRE-REGISTERED strategy parameter.
#
# What the pipeline does with it (pipeline.py _finalize_quote_result): a quote whose est_net_profit_usd is below the
# threshold writes NO ShadowOrder at all -- so every order in a shadow_orders.jsonl already satisfies
# est_net >= threshold of THAT run, and "planned execution" == "an order exists". The offline reports (daily_report /
# gate_check / sensitivity) had no idea what the threshold was: re-reading a run's orders under a DIFFERENT threshold
# (e.g. a counterfactual 0.03 on a threshold-0 run) was possible only by hand, and a mismatch went unnoticed. The
# helpers below make it explicit: the threshold is read from run_summary.json (written by the runner), an explicit CLI
# value wins, a disagreement between the two is surfaced as a warning, and only orders with est_net >= threshold are
# counted as "planned execution" in every population (valid-sample ratio, G2-STRICT, sensitivity tallies). The G2-STRICT
# and is_valid_sample definitions themselves are untouched.
# ---------------------------------------------------------------------------
def load_run_summary(run_dir: Path) -> Optional[Dict[str, Any]]:
    """run_summary.json of a session directory (None when absent / unreadable / not an object)."""
    rs = Path(run_dir) / "run_summary.json"
    if not rs.exists():
        return None
    try:
        data = json.loads(rs.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _as_float(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def run_summary_min_net_profit(run_summary: Optional[Dict[str, Any]]) -> Optional[float]:
    """The threshold the run itself registered: run_summary top-level `min_net_profit_usd`, else
    local_prescreen.config.min_net_profit_usd; None for runs that never wrote one (pre-S8, or S8 off + threshold 0)."""
    if not run_summary:
        return None
    v = _as_float(run_summary.get("min_net_profit_usd"))
    if v is not None:
        return v
    cfg = ((run_summary.get("local_prescreen") or {}).get("config") or {})
    return _as_float(cfg.get("min_net_profit_usd")) if isinstance(cfg, dict) else None


_THR_TOL = 1e-12


def resolve_min_net_profit(run_summary: Optional[Dict[str, Any]], cli_value: Optional[float] = None) -> Dict[str, Any]:
    """Threshold used by the offline reports. Precedence: explicit CLI value > run_summary > None (no filtering, the
    legacy behaviour). `mismatch` is True when BOTH are known and differ (alarm text in `warning`)."""
    rs_val = run_summary_min_net_profit(run_summary)
    cli = None if cli_value is None else float(cli_value)
    if cli is not None:
        thr, source = cli, "cli"
    elif rs_val is not None:
        thr, source = rs_val, "run_summary"
    else:
        thr, source = None, "none"
    mismatch = cli is not None and rs_val is not None and abs(cli - rs_val) > _THR_TOL
    warning = None
    if mismatch:
        warning = (
            f"min_net_profit_usd MISMATCH: CLI ${cli:g} vs run_summary.json ${rs_val:g} (the value this run was "
            f"actually executed with); the CLI value is used. " + (
                "Orders below the run's own threshold were never written, so a CLI value lower than the run's "
                "cannot add them back." if cli < rs_val else
                "The extra cut is applied offline to an already-written order set: a post-hoc counterfactual, not a "
                "pre-registered parameter."))
    if thr is None:
        note = "未登记最小净利阈值（run_summary 无该字段且未传 --min-net-profit-usd）：不做阈值过滤（旧口径）。"
    elif source == "run_summary" or (rs_val is not None and not mismatch):
        note = f"阈值 ${thr:g} 为事先登记（run_summary.json 记录的会话运行阈值" + ("，CLI 传参与之一致" if source == "cli" else "") + "）。"
    else:
        note = (f"阈值 ${thr:g} 来自 CLI，" + ("run_summary 登记值为 $%g" % rs_val if rs_val is not None else "run_summary 无登记值")
                + "：事后口径（反事实），不是事先登记的策略参数。")
    return {
        "threshold_usd": thr, "source": source, "cli_value": cli, "run_summary_value": rs_val,
        "mismatch": mismatch, "warning": warning, "note": note,
    }


def filter_run_data_by_min_net(run_data: Dict[str, Any], threshold_usd: Optional[float]) -> Dict[str, Any]:
    """Sub-view of run_data holding only the orders with est_net_profit_usd >= threshold_usd ("planned execution").
    threshold None -> run_data unchanged (same object). Records what was excluded under `min_net_profit_filter`."""
    if threshold_usd is None:
        return run_data

    def _keep(o: Dict[str, Any]) -> bool:
        return float(o.get("est_net_profit_usd") or 0.0) >= threshold_usd

    joined = [(o, c) for o, c in run_data["joined"] if _keep(o)]
    out = dict(run_data)
    out["orders"] = [o for o in run_data["orders"] if _keep(o)]
    out["joined"] = joined
    out["unmatched_orders"] = sum(1 for _o, c in joined if c is None)
    out["min_net_profit_filter"] = {
        "threshold_usd": threshold_usd,
        "orders_before": len(run_data["orders"]),
        "orders_after": len(out["orders"]),
        "orders_excluded_below_threshold": len(run_data["orders"]) - len(out["orders"]),
    }
    return out


def rejudge_verdict(
    order: Dict[str, Any], closing: Optional[Dict[str, Any]],
    block_time_table: BlockLocalTimeTable, submit_latency_ms: float,
) -> str:
    if closing is None:
        return "UNMATCHED"
    closing_block = closing.get("closing_block_number")
    if closing_block is None:
        return "STILL_OPEN"
    quote_completed_at = order.get("quote_completed_at_utc") or closing.get("quote_completed_at_utc")
    if quote_completed_at is None:
        return "INDETERMINATE"
    planned_submit_at_new = float(quote_completed_at) + submit_latency_ms / 1000.0
    est_block = block_time_table.estimate_submit_block(planned_submit_at_new)
    if est_block is None:
        return "INDETERMINATE"
    if closing_block > est_block:
        return "WIN"
    if closing_block < est_block:
        return "LOSE"
    return "TIE"


def _empty_tally() -> Dict[str, int]:
    return {"WIN": 0, "LOSE": 0, "TIE": 0, "STILL_OPEN": 0, "INDETERMINATE": 0, "UNMATCHED": 0}


def ru_degrade_bucket(order: Dict[str, Any]) -> str:
    return str(order.get("ru_degrade_level_at_detection") or 0)


def _event_agg_for(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not records:
        return {"per_order_counts": {}, "per_event_counts": {}, "total_orders": 0,
                "total_independent_events": 0, "mixed_verdict_events": 0}
    return aggregate_closing_verdicts_by_event(records)


SCHEDULER_COMPARABILITY_NOTE = (
    "priority 模式下同键（pool_cheap, pool_expensive, 触发块）信号只保留 excess_bps 最大的一个去报价，"
    "订单的 excess 分布因此系统性高于 fifo；两种模式的 WIN 率与利润不能直接比较或合并，"
    "本工具从不跨模式合并统计。"
)


def order_scheduler(order: Dict[str, Any]) -> str:
    """R20-QSCHED: the quote scheduler that produced an order. Records written
    before the field existed (pre-R20-QSCHED) were necessarily fifo."""
    return str(order.get("quote_scheduler") or "fifo")


def scheduler_info(run_data: Dict[str, Any], run_summary_mode: Optional[str] = None) -> Dict[str, Any]:
    """Counts orders per scheduler mode. `mixed` when more than one mode is
    present, or when run_summary.json names a mode no order carries while
    orders exist (an inconsistent run directory) -- either way statistics
    must NOT be pooled across modes."""
    counts: Dict[str, int] = {}
    for o in run_data.get("orders", []):
        m = order_scheduler(o)
        counts[m] = counts.get(m, 0) + 1
    modes = set(counts)
    inconsistent = bool(run_summary_mode and counts and run_summary_mode not in modes)
    if run_summary_mode and not counts:
        modes.add(run_summary_mode)
    mixed = len(modes) > 1 or inconsistent
    mode = None if mixed else (next(iter(modes)) if modes else (run_summary_mode or None))
    warning = None
    if mixed:
        warning = (
            f"MIXED quote_scheduler in one run directory (orders: {counts}; run_summary: {run_summary_mode}) -- "
            f"statistics are reported per mode and are NOT pooled; gate decisions are UNKNOWN for this data. "
            + SCHEDULER_COMPARABILITY_NOTE
        )
    return {"mode": mode, "mixed": mixed, "order_counts": counts, "run_summary": run_summary_mode, "warning": warning}


# ---------------------------------------------------------------------------
# R20-LPON: local_prescreen stratification & comparability rules
# ---------------------------------------------------------------------------
PRESCREEN_COMPARABILITY_NOTE = (
    "on 模式改变了被送去 eth_call 报价的信号总体，on 与其它模式（off, audit）的数据不能直接比较或合并；"
    "audit 不改变送 eth_call 的信号，off 与 audit 视为同一信号总体 (R20-LPON-FIX，可合并判定)。"
    "本工具从不把 on 与其它模式合并统计。"
)

PRESCREEN_POPULATION_OFF_AUDIT = "off+audit"


def prescreen_population(mode: Optional[str]) -> str:
    """R20-LPON-FIX: the SIGNAL POPULATION a local_prescreen mode sends to eth_call. audit never changes it, so
    off and audit are one population ("off+audit"); on filters it and stands alone."""
    if mode in ("off", "audit", None, ""):
        return PRESCREEN_POPULATION_OFF_AUDIT
    return str(mode)


def order_prescreen(order: Dict[str, Any], fallback_mode: Optional[str] = None) -> str:
    """R20-LPON: the local_prescreen mode that produced an order. An order with
    local_prescreen_decision set was produced under 'on'; otherwise fallback_mode
    or 'off'."""
    if order.get("local_prescreen_decision"):
        return "on"
    if order.get("local_prescreen"):
        return str(order["local_prescreen"])
    return fallback_mode or "off"


def extract_prescreen_mode(run_summary: Optional[Dict[str, Any]]) -> str:
    """R20-LPON: extract local_prescreen mode from run_summary dict."""
    if not run_summary:
        return "off"
    lp = run_summary.get("local_prescreen")
    if isinstance(lp, dict):
        return str(lp.get("mode") or lp.get("config", {}).get("local_prescreen") or "audit")
    if isinstance(lp, str):
        return lp
    return "off"


def prescreen_info(run_data: Dict[str, Any], run_summary_mode: Optional[str] = None) -> Dict[str, Any]:
    """R20-LPON: Counts orders per local_prescreen mode. `mixed` when more than one mode
    is present, or when run_summary.json names a mode no order carries while
    orders exist (an inconsistent run directory) -- statistics must NOT be pooled."""
    counts: Dict[str, int] = {}
    pop_counts: Dict[str, int] = {}
    fb = run_summary_mode if run_summary_mode in ("off", "audit") else "off"
    for o in run_data.get("orders", []):
        m = order_prescreen(o, fallback_mode=fb)
        counts[m] = counts.get(m, 0) + 1
        pop = prescreen_population(m)
        pop_counts[pop] = pop_counts.get(pop, 0) + 1
    # R20-LPON-FIX: comparability is judged on POPULATIONS (off and audit are the same one); `order_counts` stays
    # per raw mode for display.
    pops = set(pop_counts)
    rs_pop = prescreen_population(run_summary_mode) if run_summary_mode else None
    inconsistent = bool(rs_pop and pop_counts and rs_pop not in pops)
    if rs_pop and not pop_counts:
        pops.add(rs_pop)
    mixed = len(pops) > 1 or inconsistent
    if mixed:
        mode = None
    elif len(counts) > 1:
        mode = next(iter(pops))  # several raw modes of ONE population (off + audit)
    else:
        mode = next(iter(counts)) if counts else (run_summary_mode or "off")
    warning = None
    if mixed:
        warning = (
            f"MIXED local_prescreen in one run directory (orders: {counts}; run_summary: {run_summary_mode}) -- "
            f"statistics are reported per mode and are NOT pooled; gate decisions are UNKNOWN for this data. "
            + PRESCREEN_COMPARABILITY_NOTE
        )
    return {"mode": mode, "mixed": mixed, "order_counts": counts, "population_counts": pop_counts,
            "run_summary": run_summary_mode, "warning": warning}


def filter_run_data_by_prescreen(run_data: Dict[str, Any], mode: str, fallback_mode: Optional[str] = None) -> Dict[str, Any]:
    """R20-LPON: Sub-view of run_data holding only the orders of one prescreen mode. R20-LPON-FIX: `mode` may also be a
    population label ("off+audit"), which matches both off and audit orders."""
    def _hit(o: Dict[str, Any]) -> bool:
        m = order_prescreen(o, fallback_mode=fallback_mode)
        return m == mode or prescreen_population(m) == mode

    joined = [(o, c) for o, c in run_data["joined"] if _hit(o)]
    out = dict(run_data)
    out["orders"] = [o for o in run_data["orders"] if _hit(o)]
    out["joined"] = joined
    out["unmatched_orders"] = sum(1 for _o, c in joined if c is None)
    return out


def filter_run_data_by_scheduler(run_data: Dict[str, Any], mode: str) -> Dict[str, Any]:
    """Sub-view of run_data holding only the orders of one scheduler mode."""
    joined = [(o, c) for o, c in run_data["joined"] if order_scheduler(o) == mode]
    out = dict(run_data)
    out["orders"] = [o for o in run_data["orders"] if order_scheduler(o) == mode]
    out["joined"] = joined
    out["unmatched_orders"] = sum(1 for _o, c in joined if c is None)
    return out


def trigger_pool_of(order: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """R20-QSCHED: which of the order's two pools was the one whose own log
    TRIGGERED the signal, as (pool_address, "cheap"|"expensive"), or None
    when it cannot be determined from the record. Zero-RPC: the trigger
    pool is the leg whose pre-quote state snapshot carries the signal's own
    (block, logIndex) -- the other leg's snapshot is an older log's state
    (logIndex is unique within a block, and the block is checked too)."""
    sig_log_index = order.get("signal_log_index")
    if sig_log_index is None:
        return None
    target_block = order.get("target_block", order.get("detected_at_block"))
    for role in ("cheap", "expensive"):
        pool = order.get(f"pool_{role}")
        snap = order.get(f"pool_state_{role}_pre_quote") or {}
        if not pool or snap.get("pool") != pool:
            continue
        if snap.get("log_index") != sig_log_index:
            continue
        snap_block = snap.get("block_number")
        if snap_block is not None and target_block is not None and snap_block != target_block:
            continue
        return (pool, role)
    return None


def trigger_cluster_key(order: Dict[str, Any]) -> Tuple[Any, ...]:
    """R20-QSCHED: the "trigger cluster" an order belongs to -- one real
    triggering log fans out into an order per counterparty pool (dozens, see
    WHY_WE_LOSE_20261001_CN.md), so a cluster is: same target_block + same
    trigger pool + same direction (the order's quote direction and whether
    the trigger pool was the cheap or the expensive leg). When the trigger
    pool cannot be identified (old records without signal_log_index /
    pre-quote snapshots) the key degrades to the pre-existing event key
    (target_block, sorted pool pair) plus direction, so such orders are
    never merged MORE aggressively than the per-event口径 already does."""
    target_block = order.get("target_block")
    direction = order.get("direction")
    trig = trigger_pool_of(order)
    if trig is not None:
        return (target_block, "trigger", trig[0], direction, trig[1])
    pair = tuple(sorted([order.get("pool_cheap") or "", order.get("pool_expensive") or ""]))
    return (target_block, "pair", pair, direction, None)


_CLUSTER_VERDICT_PRIORITY = {"WIN": 0, "TIE": 1, "LOSE": 2, "STILL_OPEN": 3}


def aggregate_verdicts_by_cluster(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """R20-QSCHED: per-trigger-cluster analogue of
    pipeline.aggregate_closing_verdicts_by_event. Each record needs
    "cluster_key" (see trigger_cluster_key) and "verdict"; one representative
    verdict per cluster by WIN > TIE > LOSE > STILL_OPEN (clusters whose
    members disagree are counted in mixed_verdict_clusters). REFERENCE
    table only -- never feeds a gate decision."""
    groups: Dict[Any, List[str]] = {}
    for r in records:
        groups.setdefault(r["cluster_key"], []).append(r.get("verdict"))
    per_cluster_counts: Dict[str, int] = {}
    mixed = 0
    for verdicts in groups.values():
        vset = set(verdicts)
        if len(vset) > 1:
            mixed += 1
        rep = min(vset, key=lambda v: _CLUSTER_VERDICT_PRIORITY.get(v, 99))
        per_cluster_counts[rep] = per_cluster_counts.get(rep, 0) + 1
    return {
        "per_cluster_counts": per_cluster_counts,
        "total_orders": len(records),
        "total_trigger_clusters": len(groups),
        "mixed_verdict_clusters": mixed,
    }


def compute_sensitivity(
    run_data: Dict[str, Any], submit_latencies_ms: Tuple[float, ...], valid_predicate: Any = None,
) -> Dict[str, Any]:
    # R20-S3FIX: per_order_valid/per_event_valid -- level0, non-warmup orders
    # that ALSO pass dispatch §4's is_valid_sample (tax KNOWN, fee VERIFIED,
    # lag in [0,2], ...). The plain per_order/per_event headline still counts
    # every level0 order (incl. tax UNKNOWN, whose profit is not tax-adjusted:
    # S2b at 30ms had 58% of WIN orders from UNKNOWN-tax orders), so it is a
    # REFERENCE view only; GO/NO-GO reads the *_valid figures. Lazy import:
    # daily_report imports this module at top level.
    if valid_predicate is None:
        from tools.shadow.daily_report import is_valid_sample as valid_predicate
    joined = run_data["joined"]
    block_time_table = run_data["block_time_table"]
    results: Dict[str, Any] = {}

    for latency_ms in submit_latencies_ms:
        # Q1 review (PR #60): the headline WIN/LOSE/TIE and valid-sample
        # counts must reflect a HEALTHY RU budget (ru_degrade_level_at_
        # detection == 0) -- a degraded period's own signal population is
        # itself biased (e.g. the raised min-excess-multiplier step only
        # lets larger-than-normal gaps through), so it is tallied
        # SEPARATELY, never silently pooled into the same headline figure.
        # per_order_all/per_event_all below keep the previous (pre-review)
        # pooled-across-everything view for total visibility only -- NOT the
        # metric a GO/NO-GO decision should read.
        #
        # Coordinator review 2026-09-28: a warmup order (market refs unknown
        # at detection, R19-RU -- see pipeline.PipelineStats.signals_warmup
        # and daily_report.py's own level0/degraded/warmup split) was being
        # silently pooled into per_order_level0/per_event ("level0") here,
        # unlike daily_report.py's is_valid_sample population which already
        # excludes it. That let gate_check.py's gate 3 (12ms->60ms direction
        # stability) and daily_report.py's own headline sensitivity table
        # read a WIN/LOSE/TIE mix that dispatch §4's valid-sample population
        # does not include. warmup orders are now split out into their own
        # per_order_warmup/per_event_warmup bucket, same principle as the
        # degraded split -- reported for visibility, never pooled into the
        # level0 headline.
        per_order_all = _empty_tally()
        per_order_level0 = _empty_tally()
        per_order_degraded = _empty_tally()
        per_order_warmup = _empty_tally()
        per_order_valid = _empty_tally()
        buckets: Dict[str, Dict[str, Dict[str, int]]] = {
            "lag_blocks": {}, "tax_status": {}, "fee_status": {}, "pool_type": {}, "ru_degrade_level": {},
        }
        event_input_all: List[Dict[str, Any]] = []
        event_input_level0: List[Dict[str, Any]] = []
        event_input_degraded: List[Dict[str, Any]] = []
        event_input_warmup: List[Dict[str, Any]] = []
        event_input_valid: List[Dict[str, Any]] = []
        # R20-QSCHED: same populations, deduplicated per TRIGGER cluster
        # (reference columns only; every existing figure is unchanged).
        cluster_input_level0: List[Dict[str, Any]] = []
        cluster_input_valid: List[Dict[str, Any]] = []

        for order, closing in joined:
            verdict = rejudge_verdict(order, closing, block_time_table, latency_ms)
            per_order_all[verdict] = per_order_all.get(verdict, 0) + 1
            is_warmup = bool(order.get("warmup"))
            degrade_level = order.get("ru_degrade_level_at_detection") or 0
            is_degraded = degrade_level > 0
            if is_warmup:
                target_order_tally = per_order_warmup
            elif is_degraded:
                target_order_tally = per_order_degraded
            else:
                target_order_tally = per_order_level0
            target_order_tally[verdict] = target_order_tally.get(verdict, 0) + 1
            is_valid_here = (not is_warmup) and (not is_degraded) and bool(valid_predicate(order, closing))
            if is_valid_here:
                per_order_valid[verdict] = per_order_valid.get(verdict, 0) + 1

            for bucket_name, key in (
                ("lag_blocks", lag_bucket(order.get("lag_blocks_at_quote"))),
                ("tax_status", order.get("tax_status") or "UNKNOWN"),
                ("fee_status", order.get("fee_status") or "UNVERIFIED"),
                ("pool_type", pool_type_bucket(order)),
                ("ru_degrade_level", ru_degrade_bucket(order)),
            ):
                tally = buckets[bucket_name].setdefault(key, _empty_tally())
                tally[verdict] = tally.get(verdict, 0) + 1

            if closing is not None:
                event_rec = {
                    "target_block": closing.get("target_block"),
                    "pool_cheap": closing.get("pool_cheap"),
                    "pool_expensive": closing.get("pool_expensive"),
                    "verdict": verdict if verdict not in ("INDETERMINATE", "UNMATCHED") else "STILL_OPEN",
                }
                event_input_all.append(event_rec)
                if is_warmup:
                    event_input_warmup.append(event_rec)
                elif is_degraded:
                    event_input_degraded.append(event_rec)
                else:
                    event_input_level0.append(event_rec)
                if is_valid_here:
                    event_input_valid.append(event_rec)
                cluster_rec = {"cluster_key": trigger_cluster_key(order), "verdict": event_rec["verdict"]}
                if not is_warmup and not is_degraded:
                    cluster_input_level0.append(cluster_rec)
                if is_valid_here:
                    cluster_input_valid.append(cluster_rec)

        event_agg_all = _event_agg_for(event_input_all)
        event_agg_level0 = _event_agg_for(event_input_level0)
        event_agg_degraded = _event_agg_for(event_input_degraded)
        event_agg_warmup = _event_agg_for(event_input_warmup)
        event_agg_valid = _event_agg_for(event_input_valid)
        cluster_agg_level0 = aggregate_verdicts_by_cluster(cluster_input_level0)
        cluster_agg_valid = aggregate_verdicts_by_cluster(cluster_input_valid)

        results[str(latency_ms)] = {
            "submit_latency_ms": latency_ms,
            # HEADLINE (level 0: no RU degradation active at detection, AND
            # not a warmup order):
            "per_order": per_order_level0,
            "per_event": event_agg_level0["per_event_counts"],
            "total_independent_events": event_agg_level0["total_independent_events"],
            "mixed_verdict_events": event_agg_level0["mixed_verdict_events"],
            # R20-S3FIX: the GO/NO-GO population (level0 + non-warmup +
            # is_valid_sample); "per_order"/"per_event" above are reference.
            "per_order_valid": per_order_valid,
            "per_event_valid": event_agg_valid["per_event_counts"],
            "total_independent_events_valid": event_agg_valid["total_independent_events"],
            # R20-QSCHED: trigger-cluster口径 (same target_block + trigger
            # pool + direction), REFERENCE ONLY -- gates keep reading the
            # per-order/per-event figures above.
            "per_cluster": cluster_agg_level0["per_cluster_counts"],
            "total_trigger_clusters": cluster_agg_level0["total_trigger_clusters"],
            "mixed_verdict_clusters": cluster_agg_level0["mixed_verdict_clusters"],
            "per_cluster_valid": cluster_agg_valid["per_cluster_counts"],
            "total_trigger_clusters_valid": cluster_agg_valid["total_trigger_clusters"],
            "mixed_verdict_clusters_valid": cluster_agg_valid["mixed_verdict_clusters"],
            # Kept SEPARATE -- never pooled into the headline above.
            "per_order_degraded": per_order_degraded,
            "per_event_degraded": event_agg_degraded["per_event_counts"],
            "total_independent_events_degraded": event_agg_degraded["total_independent_events"],
            # Kept SEPARATE -- never pooled into the headline above (R19-RU).
            "per_order_warmup": per_order_warmup,
            "per_event_warmup": event_agg_warmup["per_event_counts"],
            "total_independent_events_warmup": event_agg_warmup["total_independent_events"],
            # Pooled-across-everything view (including warmup/degraded), for
            # total visibility only.
            "per_order_all": per_order_all,
            "per_event_all": event_agg_all["per_event_counts"],
            "total_independent_events_all": event_agg_all["total_independent_events"],
            "mixed_verdict_events_all": event_agg_all["mixed_verdict_events"],
            "buckets": buckets,
        }
    return results


def check_direction_stable(
    results: Dict[str, Any], low_ms: float = 12.0, high_ms: float = 60.0, event_key: str = "per_event",
) -> Optional[bool]:
    """
    Dispatch §6 gate #3: "从 12ms 到 60ms，结论方向不翻转". "Direction" here
    is WIN rate's sign (event-level WIN count > 0) -- returns True/False, or
    None if either latency's results are unavailable in this report.

    R20-S3FIX: `event_key` picks the population -- "per_event" (all level-0
    orders, the historical default) or "per_event_valid" (§4 valid samples
    only; None is returned when a pre-fix sensitivity.json lacks that key).
    """
    low = results.get(str(low_ms))
    high = results.get(str(high_ms))
    if low is None or high is None:
        return None
    if event_key not in low or event_key not in high:
        return None
    low_win = low[event_key].get("WIN", 0) > 0
    high_win = high[event_key].get("WIN", 0) > 0
    return low_win == high_win


def _run_summary_prescreen_mode(run_dir: Path) -> Optional[str]:
    """R20-LPON-FIX: the local_prescreen mode run_summary.json names (None when absent/unreadable), the fallback for
    orders that carry no mode of their own -- so an audit session reads "audit", not "off"."""
    rs = Path(run_dir) / "run_summary.json"
    if not rs.exists():
        return None
    try:
        return extract_prescreen_mode(json.loads(rs.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def render_markdown(
    run_dir: Path, run_data: Dict[str, Any], results: Dict[str, Any], g2_strict: Optional[Dict[str, Any]] = None,
) -> str:
    skipped = run_data.get("files", {}).get("skipped_non_order_files") or []
    lines = [
        f"# Sensitivity report: {run_dir}",
        "",
        f"- Orders loaded: {len(run_data['orders'])}",
        f"- Closing-verdict records loaded: {len(run_data['closing_records'])}",
        f"- Orders with no matching closing-verdict record (UNMATCHED): {run_data['unmatched_orders']}",
        f"- quote_scheduler (orders in this report): {scheduler_info(run_data)['order_counts'] or 'n/a'}",
        f"- 口径说明: {SCHEDULER_COMPARABILITY_NOTE}",
        f"- local_prescreen (orders in this report): "
        f"{prescreen_info(run_data, _run_summary_prescreen_mode(run_dir))['order_counts'] or 'n/a'}",
        f"- 口径说明: {PRESCREEN_COMPARABILITY_NOTE}",
    ]
    if skipped:
        lines.append(f"- Skipped non-order files: {', '.join(skipped)}")

    if g2_strict:
        p_all_str = f"{g2_strict['profit_to_cost_multiple']:.4f}x" if g2_strict.get('profit_to_cost_multiple') is not None else "N/A"
        p_ex5_str = f"{g2_strict['ex_top5_multiple']:.4f}x" if g2_strict.get('ex_top5_multiple') is not None else "N/A"
        mc = g2_strict.get("median_check") or {}
        cr = g2_strict.get("criteria_results") or {}
        lines += [
            "",
            "## Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms, 触发簇全成本口径)",
            "",
            f"- **判定结果**: {g2_strict.get('verdict')}",
            f"- **全部簇利润/成本比**: {p_all_str} (阈值 >= 3.0x: {'PASS' if cr.get('a_all_clusters_multiple_gte_3') else 'FAIL'})",
            f"- **去Top5后利润/成本比**: {p_ex5_str} (阈值 >= 3.0x: {'PASS' if cr.get('b_ex_top5_multiple_gte_3') else 'FAIL'}) [去Top5时分子和分母同时剔除这 5 个簇]",
            f"- **WIN 触发簇数量**: {g2_strict.get('win_cluster_count', 0)} / 全部簇 {g2_strict.get('total_clusters', 0)} (阈值 >= 30: {'PASS' if cr.get('c_win_clusters_gte_30') else 'FAIL'})",
            f"- **中位数检查**: WIN 簇净利中位数 ${mc.get('median_win_est_net_usd', 0.0):.4f} vs 2x成本中位数 ${mc.get('required_hurdle_usd', 0.0):.4f} ({'PASS' if mc.get('passes') else 'FAIL'})",
        ]

    lines += [
        "",
        "## VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup -- the decision basis)",
        "",
        "| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for latency_ms in sorted(results.keys(), key=float):
        r = results[latency_ms]
        po, pe = r.get("per_order_valid", {}), r.get("per_event_valid", {})
        lines.append(
            f"| {latency_ms} | {po.get('WIN', 0)} | {po.get('LOSE', 0)} | {po.get('TIE', 0)} | "
            f"{po.get('STILL_OPEN', 0)} | {pe.get('WIN', 0)} | {pe.get('LOSE', 0)} | {pe.get('TIE', 0)} | "
            f"{r.get('total_independent_events_valid', 0)} |"
        )
    lines += [
        "",
        "## 触发簇口径 (R20-QSCHED, 仅参考 -- NOT a decision basis)",
        "",
        "两种口径并列：订单口径 (per-order，每个 ShadowOrder 算一次，原口径、门槛判定仍用它) 与 "
        "触发簇口径 (per-trigger-cluster：同 target_block + 同一触发池 + 同方向 的订单合并为一个簇，"
        "因为同一笔触发日志会对每个对手池各派生一个订单，实为同一个机会；簇内取 WIN>TIE>LOSE>STILL_OPEN 代表裁决)。"
        "下表为 VALID samples (level 0, 非 warmup, is_valid_sample) 的对照。",
        "",
        "| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | WIN (cluster) | LOSE (cluster) | TIE (cluster) | trigger_clusters |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for latency_ms in sorted(results.keys(), key=float):
        r = results[latency_ms]
        po, pc = r.get("per_order_valid", {}), r.get("per_cluster_valid", {})
        lines.append(
            f"| {latency_ms} | {po.get('WIN', 0)} | {po.get('LOSE', 0)} | {po.get('TIE', 0)} | "
            f"{pc.get('WIN', 0)} | {pc.get('LOSE', 0)} | {pc.get('TIE', 0)} | "
            f"{r.get('total_trigger_clusters_valid', 0)} |"
        )
    lines += [
        "",
        "## Headline, ALL level-0 orders (ru_degrade_level_at_detection == 0; includes tax UNKNOWN -- REFERENCE ONLY, NOT a decision basis)",
        "",
        "| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for latency_ms in sorted(results.keys(), key=float):
        r = results[latency_ms]
        po, pe = r["per_order"], r["per_event"]
        lines.append(
            f"| {latency_ms} | {po.get('WIN', 0)} | {po.get('LOSE', 0)} | {po.get('TIE', 0)} | "
            f"{po.get('STILL_OPEN', 0)} | {pe.get('WIN', 0)} | {pe.get('LOSE', 0)} | {pe.get('TIE', 0)} | "
            f"{r['total_independent_events']} |"
        )
    direction_stable = check_direction_stable(results)
    lines += [
        "",
        f"**12ms->60ms WIN-direction stable (headline, level 0 only):** {direction_stable}",
        "",
        "## Degraded (ru_degrade_level_at_detection > 0 -- kept separate, NEVER pooled into the headline above)",
        "",
        "| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) | independent_events |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for latency_ms in sorted(results.keys(), key=float):
        r = results[latency_ms]
        po, pe = r["per_order_degraded"], r["per_event_degraded"]
        lines.append(
            f"| {latency_ms} | {po.get('WIN', 0)} | {po.get('LOSE', 0)} | {po.get('TIE', 0)} | "
            f"{po.get('STILL_OPEN', 0)} | {pe.get('WIN', 0)} | {pe.get('LOSE', 0)} | {pe.get('TIE', 0)} | "
            f"{r['total_independent_events_degraded']} |"
        )
    lines += [
        "",
        "## All (headline + degraded pooled -- total visibility only, NOT a GO/NO-GO input)",
        "",
        "| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN |",
        "|---|---|---|---|---|",
    ]
    for latency_ms in sorted(results.keys(), key=float):
        po = results[latency_ms]["per_order_all"]
        lines.append(f"| {latency_ms} | {po.get('WIN', 0)} | {po.get('LOSE', 0)} | {po.get('TIE', 0)} | {po.get('STILL_OPEN', 0)} |")
    lines += [
        "",
        "## Buckets (per submit_latency_ms, over ALL orders regardless of ru_degrade_level)",
    ]
    for latency_ms in sorted(results.keys(), key=float):
        r = results[latency_ms]
        lines.append(f"\n### submit_latency_ms={latency_ms}")
        for bucket_name, bucket_vals in r["buckets"].items():
            lines.append(f"\n**{bucket_name}**")
            lines.append("| value | WIN | LOSE | TIE | STILL_OPEN |")
            lines.append("|---|---|---|---|---|")
            for key, tally in sorted(bucket_vals.items()):
                lines.append(f"| {key} | {tally.get('WIN', 0)} | {tally.get('LOSE', 0)} | {tally.get('TIE', 0)} | {tally.get('STILL_OPEN', 0)} |")
    return "\n".join(lines) + "\n"


def run_sensitivity(
    run_dir: Path, submit_latencies_ms: Tuple[float, ...] = DEFAULT_SUBMIT_LATENCIES_MS,
    run_summary_mode: Optional[str] = None,
    run_summary_prescreen_mode: Optional[str] = None,
    min_net_profit_usd: Optional[float] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """R20-QSCHED & R20-LPON: when orders of more than one quote_scheduler or
    local_prescreen are present the results are computed PER MODE ("by_scheduler" /
    "by_local_prescreen") and the pooled submit_latency_ms_results is left empty
    -- modes are never merged."""
    run_data = load_run_data(run_dir)
    # R20-S8: min-net-profit threshold (CLI > run_summary.json > none); only orders >= threshold are "planned execution".
    thr_info = resolve_min_net_profit(load_run_summary(run_dir), min_net_profit_usd)
    run_data = filter_run_data_by_min_net(run_data, thr_info["threshold_usd"])
    rs_data = None
    if run_summary_mode is None or run_summary_prescreen_mode is None:
        rs = run_dir / "run_summary.json"
        if rs.exists():
            try:
                rs_data = json.loads(rs.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                rs_data = None
    if run_summary_mode is None and rs_data:
        run_summary_mode = rs_data.get("quote_scheduler")
    if run_summary_prescreen_mode is None:
        run_summary_prescreen_mode = extract_prescreen_mode(rs_data)

    info = scheduler_info(run_data, run_summary_mode)
    p_info = prescreen_info(run_data, run_summary_prescreen_mode)
    report: Dict[str, Any] = {
        "schema_version": "r18-sensitivity/1.0",
        "run_dir": str(run_dir),
        "files": run_data["files"],
        "orders_loaded": len(run_data["orders"]),
        "closing_records_loaded": len(run_data["closing_records"]),
        "unmatched_orders": run_data["unmatched_orders"],
        "quote_scheduler": info,
        "local_prescreen": p_info,
    }
    if thr_info["threshold_usd"] is not None or thr_info["warning"]:
        report["min_net_profit"] = dict(thr_info, **{k: v for k, v in (run_data.get("min_net_profit_filter") or {}).items()
                                                      if k != "threshold_usd"})
    from tools.shadow.gate_check import evaluate_gate2_strict_for_run
    if info["mixed"] and p_info["mixed"]:
        # R20-LPON-FIX: both dimensions mixed -> one section per (scheduler, prescreen population) combination
        fb = run_summary_prescreen_mode
        combos = sorted({
            (order_scheduler(o), prescreen_population(order_prescreen(o, fallback_mode=fb)))
            for o in run_data["orders"]
        })

        def _sub(sched: str, pop: str) -> Dict[str, Any]:
            return filter_run_data_by_prescreen(filter_run_data_by_scheduler(run_data, sched), pop, fallback_mode=fb)

        report["submit_latency_ms_results"] = {}
        report["direction_stable_12_to_60ms"] = None
        report["by_scheduler_and_local_prescreen"] = {
            f"{sc}|{pop}": compute_sensitivity(_sub(sc, pop), submit_latencies_ms) for sc, pop in combos
        }
        report["gate2_strict"] = {
            "standard": "G2-STRICT",
            "verdict": "UNKNOWN",
            "note": "UNKNOWN: mixed quote_scheduler AND local_prescreen; G2-STRICT cannot be pooled.",
            "by_scheduler_and_local_prescreen": {
                f"{sc}|{pop}": evaluate_gate2_strict_for_run(
                    _sub(sc, pop), submit_latency_ms=30.0, exclude_grid_saturated=True, valid_only=True)
                for sc, pop in combos
            },
        }
        return report, run_data
    if info["mixed"]:
        by_scheduler = {
            m: compute_sensitivity(filter_run_data_by_scheduler(run_data, m), submit_latencies_ms)
            for m in sorted(info["order_counts"])
        }
        by_scheduler_g2 = {
            m: evaluate_gate2_strict_for_run(
                filter_run_data_by_scheduler(run_data, m), submit_latency_ms=30.0, exclude_grid_saturated=True, valid_only=True,
            )
            for m in sorted(info["order_counts"])
        }
        report["submit_latency_ms_results"] = {}
        report["direction_stable_12_to_60ms"] = None
        report["by_scheduler"] = by_scheduler
        report["gate2_strict"] = {
            "standard": "G2-STRICT",
            "verdict": "UNKNOWN",
            "note": "UNKNOWN: mixed quote_scheduler modes; G2-STRICT cannot be pooled.",
            "by_scheduler": by_scheduler_g2,
        }
        return report, run_data
    if p_info["mixed"]:
        fb = run_summary_prescreen_mode
        by_prescreen = {
            m: compute_sensitivity(filter_run_data_by_prescreen(run_data, m, fallback_mode=fb), submit_latencies_ms)
            for m in sorted(p_info["population_counts"])
        }
        by_prescreen_g2 = {
            m: evaluate_gate2_strict_for_run(
                filter_run_data_by_prescreen(run_data, m, fallback_mode=fb), submit_latency_ms=30.0, exclude_grid_saturated=True, valid_only=True,
            )
            for m in sorted(p_info["population_counts"])
        }
        report["submit_latency_ms_results"] = {}
        report["direction_stable_12_to_60ms"] = None
        report["by_local_prescreen"] = by_prescreen
        report["gate2_strict"] = {
            "standard": "G2-STRICT",
            "verdict": "UNKNOWN",
            "note": "UNKNOWN: mixed local_prescreen modes; G2-STRICT cannot be pooled.",
            "by_local_prescreen": by_prescreen_g2,
        }
        return report, run_data
    results = compute_sensitivity(run_data, submit_latencies_ms)
    report["submit_latency_ms_results"] = results
    report["direction_stable_12_to_60ms"] = check_direction_stable(results)
    report["gate2_strict"] = evaluate_gate2_strict_for_run(
        run_data,
        submit_latency_ms=30.0,
        exclude_grid_saturated=True,
        valid_only=True,
    )
    return report, run_data


def render_min_net_profit_lines(thr: Optional[Dict[str, Any]], flt: Optional[Dict[str, Any]] = None) -> List[str]:
    """R20-S8: markdown lines describing the min-net-profit threshold (shared by sensitivity / daily_report /
    gate_check). `thr` is resolve_min_net_profit()'s dict, `flt` the filter record (orders excluded)."""
    if not thr:
        return []
    lines = [f"- **最小净利阈值 (min_net_profit_usd)**: "
             + (f"${thr['threshold_usd']:g}" if thr.get("threshold_usd") is not None else "未登记")
             + f"（来源: {thr.get('source')}）。{thr.get('note') or ''}"]
    if flt:
        lines.append(f"- 阈值过滤: 仅 est_net >= ${flt.get('threshold_usd'):g} 的订单计入\"计划执行\"；"
                     f"{flt.get('orders_before')} 单 -> {flt.get('orders_after')} 单"
                     f"（排除 {flt.get('orders_excluded_below_threshold')} 单）。G2-STRICT / 有效样本定义不变。")
    if thr.get("warning"):
        lines.append(f"- **WARNING (R20-S8)**: {thr['warning']}")
    return lines


def render_markdown_for_report(run_dir: Path, run_data: Dict[str, Any], report: Dict[str, Any]) -> str:
    md = _render_markdown_for_report_inner(run_dir, run_data, report)
    lines = render_min_net_profit_lines(report.get("min_net_profit"), run_data.get("min_net_profit_filter"))
    if not lines:
        return md
    head, sep, rest = md.partition("\n\n")  # keep the "# Sensitivity report" title line first
    return head + "\n\n" + "\n".join(lines) + ("\n\n" + rest if sep else "")


def _render_markdown_for_report_inner(run_dir: Path, run_data: Dict[str, Any], report: Dict[str, Any]) -> str:
    info = report.get("quote_scheduler") or {}
    p_info = report.get("local_prescreen") or {}
    if info.get("mixed") and p_info.get("mixed"):
        parts = [
            f"# Sensitivity report: {run_dir}", "",
            f"**WARNING: {info['warning']}**", "",
            f"**WARNING: {p_info['warning']}**", "",
        ]
        by_g2 = (report.get("gate2_strict") or {}).get("by_scheduler_and_local_prescreen", {})
        fb = p_info.get("run_summary")
        for key, results in report.get("by_scheduler_and_local_prescreen", {}).items():
            sc, pop = key.split("|", 1)
            parts.append(f"# ===== quote_scheduler = {sc} / local_prescreen = {pop} (separate section; do not add to another's numbers) =====")
            parts.append("")
            sub = filter_run_data_by_prescreen(filter_run_data_by_scheduler(run_data, sc), pop, fallback_mode=fb)
            parts.append(render_markdown(run_dir, sub, results, g2_strict=by_g2.get(key)))
        return "\n".join(parts)
    if info.get("mixed"):
        parts = [
            f"# Sensitivity report: {run_dir}", "",
            f"**WARNING: {info['warning']}**", "",
        ]
        by_g2 = (report.get("gate2_strict") or {}).get("by_scheduler", {})
        for mode, results in report.get("by_scheduler", {}).items():
            parts.append(f"# ===== quote_scheduler = {mode} (separate section; do not add to another mode's numbers) =====")
            parts.append("")
            parts.append(render_markdown(run_dir, filter_run_data_by_scheduler(run_data, mode), results, g2_strict=by_g2.get(mode)))
        return "\n".join(parts)
    if p_info.get("mixed"):
        parts = [
            f"# Sensitivity report: {run_dir}", "",
            f"**WARNING: {p_info['warning']}**", "",
        ]
        by_g2 = (report.get("gate2_strict") or {}).get("by_local_prescreen", {})
        fb = p_info.get("run_summary")
        for mode, results in report.get("by_local_prescreen", {}).items():
            parts.append(f"# ===== local_prescreen = {mode} (separate section; do not add to another mode's numbers) =====")
            parts.append("")
            parts.append(render_markdown(run_dir, filter_run_data_by_prescreen(run_data, mode, fallback_mode=fb), results, g2_strict=by_g2.get(mode)))
        return "\n".join(parts)
    return render_markdown(run_dir, run_data, report["submit_latency_ms_results"], g2_strict=report.get("gate2_strict"))


def main() -> None:
    p = argparse.ArgumentParser(description="R18-C5 offline (zero-RPC) submit-latency sensitivity tool")
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("--out-json", type=Path, default=None, help="Defaults to <run-dir>/sensitivity.json")
    p.add_argument("--out-md", type=Path, default=None, help="Defaults to <run-dir>/sensitivity.md")
    p.add_argument("--submit-latency-ms", type=float, action="append", default=None,
                    help="May be given multiple times; defaults to 12,30,60,100,250.")
    p.add_argument("--min-net-profit-usd", type=float, default=None,
                    help="R20-S8: only orders with est_net >= this count as planned executions. Default: the value "
                         "the run registered in run_summary.json (none -> no filter). An explicit value wins; a "
                         "disagreement with run_summary is reported as a warning.")
    args = p.parse_args()

    latencies = tuple(args.submit_latency_ms) if args.submit_latency_ms else DEFAULT_SUBMIT_LATENCIES_MS
    report, run_data = run_sensitivity(args.run_dir, latencies, min_net_profit_usd=args.min_net_profit_usd)
    if (report.get("min_net_profit") or {}).get("warning"):
        print(f"[R20-S8] WARNING: {report['min_net_profit']['warning']}")
    skipped = run_data.get("files", {}).get("skipped_non_order_files") or []
    if skipped:
        print(f"[R20-DISCOVER] skipped non-order files: {skipped}")
    if report.get("quote_scheduler", {}).get("mixed"):
        print(f"[R20-QSCHED] WARNING: {report['quote_scheduler']['warning']}")
    if report.get("local_prescreen", {}).get("mixed"):
        print(f"[R20-LPON] WARNING: {report['local_prescreen']['warning']}")

    out_json = args.out_json or (args.run_dir / "sensitivity.json")
    out_md = args.out_md or (args.run_dir / "sensitivity.md")
    out_json.write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
    out_md.write_text(render_markdown_for_report(args.run_dir, run_data, report), encoding="utf-8")
    print(f"[*] wrote {out_json}")
    print(f"[*] wrote {out_md}")


if __name__ == "__main__":
    main()
