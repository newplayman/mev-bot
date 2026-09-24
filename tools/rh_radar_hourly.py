#!/usr/bin/env python3
"""
tools/rh_radar_hourly.py: R14-RADARHOURLY -- Incremental Hourly Radar for the
Robinhood Two-Pool / Cross-Pool Arbitrage Domain.

Sibling tool to tools/stock_arb_hourly.py (same overall skeleton: cursor over
processed segments, scan-then-quote split, CU-budget-bounded quoting, dynamic
report assembly with zero pre-baked conclusions), but targets the two-pool /
cross-pool opportunity domain covered by tools/radar_full_scanner.py instead
of the Robinhood-stock-token domain.

Hard constraint for this task: tools/radar_full_scanner.py MUST NOT be
modified. Every piece of scanning/quoting logic reused from it is imported,
never copy-pasted-and-diverged. Where radar_full_scanner.py has no importable
building block for something this tool needs (see load_resolved_pools()
below), a small independent function is written here instead, with a comment
explaining why it duplicates rather than imports.

Design summary (see also the project HANDOFF report for the full write-up):
- Cursor (data/rh_radar_cursor.json by default, overridable with --cursor)
  tracks {rel_path: {sha256, size}} for every segment file under raw_dir
  that has been scanned, mirroring stock_arb_hourly.py's cursor shape.
- "Sealed" segment detection reuses tools.stock_arb_hourly.is_segment_sealed
  verbatim (imported, not reimplemented) -- this task's brief is explicit
  that the sealing rule must not be reinvented.
- Unlike stock_arb_hourly.py, there is no OFFICIAL_RUN_PATTERN restriction:
  radar_full_scanner.scan_episodes() itself globs every subdirectory under
  raw_dir uniformly (raw_dir/*/segment_*.jsonl and raw_dir/segment_*.jsonl),
  with no run-directory-name filter. Introducing a stock-domain-specific name
  filter here would silently narrow "all segments" relative to what the
  reference two-pool scanner itself considers in scope.
- scan_episodes() has no parameter to scan a subset of files, so "only this
  hour's newly sealed segments" is implemented by staging symlinks to just
  those files into a throwaway temp directory (mirroring their original
  run-dir layout) and pointing scan_episodes() at that staging directory.
  See scan_new_episodes() for the documented cross-segment-continuity
  trade-off this implies (shared with stock_arb_hourly.py's own Phase 1).
- Quoting reuses radar_full_scanner.execute_precision_quotes() but that
  function takes no cu_limit parameter (R13-H3's Neyman sampler is what
  bounds its RPC volume upstream, and this tool does no such sampling). We
  call it once per candidate, in descending peak_excess_bps order, checking
  the shared client.lane_cu_consumed against --cu-limit BEFORE each call and
  stopping once the budget would be exceeded. See quote_new_episodes().
- --dry-run performs zero RPC: it never constructs an AlchemyAuditClient and
  never calls execute_precision_quotes() or any client method. It reports an
  ESTIMATE of how many candidates the CU budget could sustain, derived from
  the same static CU_WEIGHTS used for the real truncation check -- clearly
  labeled as an estimate, since real per-candidate cost varies (unsupported
  quote-token pairs and V4-unresolvable pools cost 0 CU; RESOLVED-pool
  candidates cost a fixed amount because execute_precision_quotes() resets
  its internal block/price caches on every single-candidate call here).
- All report fields are computed from real intermediate variables; narrative
  ("summary") strings are f-strings built from those same variables, never
  literal conclusion sentences (R14-RADARHOURLY anti-fabrication rule #1).

R14-RADARHOURLY follow-up (post r14/v2b merge, "ordering & budget waste
guard"): a cold-start dry-run against real production data showed the
naive "rank ALL episodes by peak_excess_bps descending, quote until CU runs
out" policy would spend the entire hourly CU budget on episodes with
peak_excess_bps in the tens or hundreds of thousands of bps. --max-excess-bps
excludes any episode whose peak_excess_bps exceeds the threshold from the
ranking/quoting queue entirely -- it is never silently dropped:
excluded_implausible_excess_count and excluded_implausible_excess_max_bps
report exactly how many and how extreme, kept separate from CU-truncation's
own unquoted_count so the two causes are never conflated. naive_diagnostic
additionally reports, purely for visibility, how many of the naive
(uncapped) top-N ranking -- N being the same CU-budget-implied candidate
count used elsewhere in this module (e.g. 138 at the default cu_limit=10000)
-- would have been excluded by the cap, so operators can see the waste the
cap prevents without the cap itself hiding anything.

DEFAULT_MAX_EXCESS_BPS parameter rationale (a documented, overridable
threshold -- not a claim that any specific number is definitively "correct"
for all future data): the reviewer computed, over the T3000 radar's full
422 net-positive samples, a maximum observed peak_excess_bps of 26,664.17;
5 of those 422 net-positive samples have peak_excess_bps > 5000 and
together contribute 36.1% of the T3000 net-positive profit total -- so a
5000 cap would have excluded real, net-positive opportunity, not just
starved-pool artifacts. Separately, the V4-full-coverage re-run's tail
3,000 samples by peak_excess_bps have p10=145,044 and p50=218,748, and are
overwhelmingly V4-V4 pairs with a median quoted net profit of -25 USDG --
i.e. that tail is compatible with drained/junk pools, not missed profit.
Comparing candidate caps against the 422-sample net-positive-profit-retained
fraction: 5,000 retains 63.9%; 20,000 retains 90.5%; 30,000/50,000/100,000
each retain 100% of that net-positive profit while still excluding 100% of
the V4-full-coverage tail. DEFAULT_MAX_EXCESS_BPS is set to 50,000 -- inside
the three cap values that retain 100% of observed net-positive profit while
excluding the V4-full tail, and roughly 1.9x the observed 422-sample maximum
(26,664.17) as headroom for peak_excess_bps values not yet observed. This is
a parameter choice made from the evidence available at the time it was set,
not an immutable constant; --max-excess-bps overrides it per run, and this
rationale should be revisited if a materially different sample (e.g. a
much larger or differently-composed radar run) is computed later.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import AlchemyAuditClient, CU_WEIGHTS
from tools.radar_full_scanner import (
    DEFAULT_RAW_DIR,
    REGISTRY_FILE,
    QUOTER_SOL_FILE,
    execute_precision_quotes,
    scan_episodes,
)
from tools.stock_arb_hourly import (
    get_segment_last_block,
    get_segment_meta,
    is_segment_sealed,
)

DEFAULT_CURSOR_FILE = ROOT / "data" / "rh_radar_cursor.json"
DEFAULT_HOURLY_DIR = ROOT / "reports" / "audit8" / "rh_radar" / "hourly"

CURSOR_SCHEMA_VERSION = "ats-rh-radar-cursor/1.0"
REPORT_SCHEMA_VERSION = "ats-rh-radar-hourly/1.0"

# Per-candidate CU margin used both to gate real quoting (quote_new_episodes)
# and to estimate a dry-run preview (build_dry_run_report). Derived from the
# same CU_WEIGHTS table AlchemyAuditClient itself uses to charge RPC calls,
# not a new invented constant: execute_precision_quotes(), invoked once per
# candidate here, resets its internal block_hash_cache/price_cache on every
# call, so a RESOLVED-pool candidate that reaches on-chain quoting always
# costs exactly one eth_getBlockByNumber + one eth_call (WETH/USDG slot0) +
# one eth_call (the universal quoter) -- this is the real fixed per-call
# cost of this tool's "call execute_precision_quotes once per candidate"
# design, not merely a safety margin.
CU_MARGIN_PER_CANDIDATE = (
    CU_WEIGHTS.get("eth_getBlockByNumber", 20) + 2 * CU_WEIGHTS.get("eth_call", 26)
)

# Implausible-excess guard (added post r14/v2b merge; see module docstring
# "ordering & budget waste guard" and "DEFAULT_MAX_EXCESS_BPS parameter
# rationale" sections for the evidence and trade-off table this threshold
# is based on -- 50,000 retains 100% of the T3000 radar's observed
# net-positive profit across its 422 net-positive samples while excluding
# 100% of the V4-full-coverage tail). Overridable via --max-excess-bps; NOT
# a hardcoded market literal in the anti-fabrication sense -- it is a
# configurable filter threshold, never written into a report field as a
# market outcome.
DEFAULT_MAX_EXCESS_BPS = 50000.0


def split_by_max_excess_bps(
    episodes: List[Dict[str, Any]], max_excess_bps: float
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Splits episodes into (plausible, implausible) by peak_excess_bps <=
    max_excess_bps. Implausible episodes are excluded from ranking/quoting
    entirely -- they never enter quote_new_episodes()'s candidate list -- but
    are counted and reported separately (excluded_implausible_excess_count /
    excluded_implausible_excess_max_bps), never silently dropped.
    """
    plausible: List[Dict[str, Any]] = []
    implausible: List[Dict[str, Any]] = []
    for ep in episodes:
        if ep.get("peak_excess_bps", 0.0) > max_excess_bps:
            implausible.append(ep)
        else:
            plausible.append(ep)
    return plausible, implausible


def compute_naive_implausible_diagnostic(
    all_episodes: List[Dict[str, Any]], naive_top_n: int, max_excess_bps: float
) -> Dict[str, Any]:
    """
    Diagnostic only (does not affect quoting): if --max-excess-bps had NOT
    been applied, and episodes were ranked by peak_excess_bps descending
    exactly as before this guard existed, how many of the top naive_top_n
    (the same CU-budget-implied candidate count used elsewhere) would have
    exceeded max_excess_bps? This makes the waste the cap prevents visible
    without the cap itself hiding it.
    """
    naive_sorted = sorted(all_episodes, key=lambda e: e.get("peak_excess_bps", 0.0), reverse=True)
    naive_top = naive_sorted[:naive_top_n] if naive_top_n > 0 else []
    naive_top_implausible = [ep for ep in naive_top if ep.get("peak_excess_bps", 0.0) > max_excess_bps]
    return {
        "naive_top_n": naive_top_n,
        "naive_top_n_actual_count": len(naive_top),
        "naive_top_n_implausible_count": len(naive_top_implausible),
        "naive_top_n_implausible_max_bps": (
            round(max(ep.get("peak_excess_bps", 0.0) for ep in naive_top_implausible), 2)
            if naive_top_implausible
            else None
        ),
    }


def load_resolved_pools(registry_file: Path) -> Dict[str, Any]:
    """
    Returns {pool_address_lower: pool_meta} for every RESOLVED pool in
    registry_file.

    This mirrors -- verbatim, field for field -- the identical inline dict
    comprehension that appears in TWO places inside tools/radar_full_scanner.py
    (scan_episodes(), ~line 642, and run_full_radar(), ~line 1458):

        {p.lower(): m for p, m in pools.items() if m.get("status") == "RESOLVED"}

    radar_full_scanner.py is under a hard no-modify constraint for this task
    (R14-RADARHOURLY) and does not expose this as an importable function --
    it is duplicated identically at both call sites there already, not
    factored out. We therefore re-implement the same one-line logic here
    rather than invent a different (and possibly diverging) way to build
    resolved_pools, and record this source-of-truth linkage here for future
    maintainers who might otherwise wonder why this isn't just imported.
    """
    if not registry_file.exists():
        raise FileNotFoundError(f"Registry file not found at {registry_file}")
    with open(registry_file, "r", encoding="utf-8") as f:
        reg_data = json.load(f)
    return {
        p.lower(): m for p, m in reg_data.get("pools", {}).items() if m.get("status") == "RESOLVED"
    }


def load_cursor(cursor_path: Path) -> Dict[str, Any]:
    if cursor_path.exists():
        try:
            with open(cursor_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as e:
            print(f"[!] Warning reading cursor {cursor_path}: {e}")
    return {
        "schema_version": CURSOR_SCHEMA_VERSION,
        "processed_segments": {},
        "max_block_seen": 0,
        "last_run_utc": None,
    }


def save_cursor(cursor_data: Dict[str, Any], cursor_path: Path) -> None:
    cursor_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = cursor_path.with_suffix(".tmp")
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(cursor_data, f, indent=2)
    temp_path.replace(cursor_path)


def enumerate_all_segment_files(raw_dir: Path) -> List[Tuple[Path, Path]]:
    """
    Returns [(seg_path, run_dir), ...] for every segment_*.jsonl file under
    raw_dir, covering exactly the same two glob shapes
    radar_full_scanner.scan_episodes() itself uses internally
    (raw_dir/*/segment_*.jsonl and raw_dir/segment_*.jsonl).

    Deliberately does NOT filter run-directory names against
    stock_arb_hourly.OFFICIAL_RUN_PATTERN: that pattern encodes a
    Robinhood-stock-token-domain governance rule (R13-L2). scan_episodes()
    applies no such filter for the two-pool/cross-pool domain -- it globs
    every subdirectory uniformly -- so adding one here would silently make
    this tool's "all segments" narrower than the reference scanner's own.
    """
    pairs: List[Tuple[Path, Path]] = []
    if not raw_dir.exists():
        return pairs
    for run_dir in sorted(p for p in raw_dir.iterdir() if p.is_dir()):
        for seg in sorted(run_dir.glob("segment_*.jsonl")):
            pairs.append((seg, run_dir))
    for seg in sorted(raw_dir.glob("segment_*.jsonl")):
        pairs.append((seg, raw_dir))
    return pairs


def find_newly_sealed_segments(
    raw_dir: Path,
    processed_set: Dict[str, Any],
) -> List[Tuple[str, Path, int, Dict[str, Any]]]:
    """
    Returns [(rel_path, seg_path, last_block, meta), ...] for every segment
    file under raw_dir that is (a) not already present in processed_set and
    (b) sealed per tools.stock_arb_hourly.is_segment_sealed() -- imported
    verbatim, not reimplemented, per this task's brief.
    """
    results: List[Tuple[str, Path, int, Dict[str, Any]]] = []
    manifest_cache: Dict[Path, Dict[str, Any]] = {}

    for seg_path, run_dir in enumerate_all_segment_files(raw_dir):
        rel_path = str(seg_path.relative_to(raw_dir))
        if rel_path in processed_set:
            continue
        if not is_segment_sealed(seg_path, run_dir):
            continue

        if run_dir not in manifest_cache:
            manifest_map: Dict[str, Any] = {}
            manifest_file = run_dir / "MANIFEST.json"
            if manifest_file.exists():
                try:
                    with open(manifest_file, "r", encoding="utf-8") as mf:
                        for item in json.load(mf):
                            fn = item.get("file_name") or (item.get("segment_id", "") + ".jsonl")
                            manifest_map[fn] = item
                except Exception:
                    pass
            manifest_cache[run_dir] = manifest_map

        last_block = get_segment_last_block(seg_path)
        meta = get_segment_meta(seg_path, manifest_cache[run_dir].get(seg_path.name))
        results.append((rel_path, seg_path, last_block, meta))

    results.sort(key=lambda x: (x[2], x[0]))
    return results


def scan_new_episodes(
    new_segments: List[Tuple[str, Path, int, Dict[str, Any]]],
    registry_file: Path,
    max_freshness_blocks: int = 50,
) -> Tuple[List[Dict[str, Any]], int, int, Dict[str, Any], Dict[str, int]]:
    """
    Scans exactly the given newly-sealed segments for two-pool/cross-pool
    episodes, by staging symlinks to them (preserving their original run-dir
    relative layout) into a throwaway temp directory and calling
    radar_full_scanner.scan_episodes() against that staging directory --
    scan_episodes() itself has no parameter to scan a subset of raw_dir, and
    it may not be modified to add one.

    Trade-off (by design, documented rather than hidden): scan_episodes()
    tracks per-pool "last seen price/block" state only within the file set
    it is given. Because each hourly call here is given only this run's
    newly sealed segments, an episode whose counterparty tick fell in an
    ALREADY-processed segment from a prior hourly run will not be joined to
    it. This mirrors stock_arb_hourly.py's own scan_sealed_segments(), whose
    pool_prices/pool_last_block dicts are likewise seeded empty on every
    call -- so this tool's incremental semantics are consistent with the
    established sibling tool's, not a new gap introduced here.
    """
    if not new_segments:
        return [], 0, 0, {}, {}

    with tempfile.TemporaryDirectory(prefix="rh_radar_stage_") as stage_dir_str:
        stage_dir = Path(stage_dir_str)
        for rel_path, seg_path, _last_block, _meta in new_segments:
            target = stage_dir / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(seg_path.resolve())

        completed_episodes, raw_ticks, stale_ticks, duration_dist, pair_counts = scan_episodes(
            raw_dir=stage_dir,
            registry_file=registry_file,
            max_freshness_blocks=max_freshness_blocks,
        )

    return completed_episodes, raw_ticks, stale_ticks, duration_dist, dict(pair_counts)


def quote_new_episodes(
    sorted_episodes: List[Dict[str, Any]],
    client: Any,
    resolved_pools: Dict[str, Any],
    cu_limit: int,
    quoter_sol_file: Path = QUOTER_SOL_FILE,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Quotes sorted_episodes (expected pre-sorted descending by
    peak_excess_bps) strictly in the given order, one candidate at a time
    via execute_precision_quotes(client, [episode], resolved_pools, ...),
    stopping BEFORE any candidate whose call could push
    client.lane_cu_consumed past cu_limit (checked against
    CU_MARGIN_PER_CANDIDATE, the real fixed per-call cost -- see its
    docstring/comment above).

    execute_precision_quotes() itself has no cu_limit parameter: R13-H3's
    Neyman sampler is what bounds its RPC volume upstream in
    radar_full_scanner.run_full_radar(), and this hourly incremental runner
    does no such sampling (every new episode is a genuine candidate). Since
    radar_full_scanner.py may not be modified to add a cu_limit parameter or
    an early-stop hook, calling it once per episode -- checking the budget
    between calls -- is how this tool achieves the same CU governance
    stock_arb_hourly.quote_candidate_episodes() gets from a single loop with
    an inline budget check.

    Returns (quoted, unquoted) where quoted is the concatenation of every
    execute_precision_quotes() result (regardless of on-chain outcome --
    QUOTED / QUOTER_REVERT / V4_QUOTE_UNSUPPORTED / etc. are all "quoted" in
    the sense that an on-chain query was attempted), and unquoted is the
    tail of sorted_episodes that never got a call because the CU budget was
    (or would have been) exhausted first.
    """
    quoted: List[Dict[str, Any]] = []
    unquoted: List[Dict[str, Any]] = []
    budget_exhausted = False

    for ep in sorted_episodes:
        if budget_exhausted or (client.lane_cu_consumed + CU_MARGIN_PER_CANDIDATE > cu_limit):
            budget_exhausted = True
            ep_unquoted = dict(ep)
            ep_unquoted["unquoted_reason"] = "CU_LIMIT_EXHAUSTED"
            unquoted.append(ep_unquoted)
            continue

        results, _stats = execute_precision_quotes(
            client=client,
            sampled_candidates=[ep],
            resolved_pools=resolved_pools,
            checkpoint_path=None,
            quoter_sol_file=quoter_sol_file,
        )
        quoted.extend(results)

    return quoted, unquoted


def _venue_combo(ep: Dict[str, Any]) -> str:
    return "+".join(sorted([str(ep.get("venue_a", "unknown")), str(ep.get("venue_b", "unknown"))]))


def build_dry_run_report(
    new_segments: List[Tuple[str, Path, int, Dict[str, Any]]],
    all_episodes: List[Dict[str, Any]],
    sorted_episodes: List[Dict[str, Any]],
    implausible_episodes: List[Dict[str, Any]],
    naive_diagnostic: Dict[str, Any],
    raw_ticks: int,
    stale_ticks: int,
    pair_counts: Dict[str, int],
    max_block_seen: int,
    cu_limit: int,
    max_excess_bps: float,
    registry_file: Path,
    cursor_file: Path,
) -> Dict[str, Any]:
    """Zero-RPC preview report. Never calls execute_precision_quotes() or any
    client method; the "would-quote" split below is an ESTIMATE derived from
    CU_MARGIN_PER_CANDIDATE, not an observed cost. sorted_episodes here is
    already the max-excess-bps-filtered, descending-peak_excess_bps ranking
    (see run_incremental_hourly_rh_radar); implausible_episodes is the
    excluded tail, reported separately, never merged into would_skip."""
    max_candidates_est = (cu_limit // CU_MARGIN_PER_CANDIDATE) if CU_MARGIN_PER_CANDIDATE > 0 else 0
    would_quote = sorted_episodes[:max_candidates_est]
    would_skip = sorted_episodes[max_candidates_est:]

    v4_count = sum(1 for ep in all_episodes if ep.get("is_v4"))
    venue_counter: Counter[str] = Counter(_venue_combo(ep) for ep in all_episodes)

    excluded_implausible_count = len(implausible_episodes)
    excluded_implausible_max_bps = (
        round(max(ep.get("peak_excess_bps", 0.0) for ep in implausible_episodes), 2)
        if implausible_episodes
        else None
    )

    summary = (
        f"DRY-RUN (zero RPC): scanned {len(new_segments)} newly sealed segment(s), "
        f"found {len(all_episodes)} episode(s) (V4-involved: {v4_count}, non-V4: {len(all_episodes) - v4_count}). "
        f"{excluded_implausible_count} episode(s) excluded from ranking as implausible "
        f"(peak_excess_bps > max_excess_bps={max_excess_bps}"
        + (f", max among excluded={excluded_implausible_max_bps}" if excluded_implausible_max_bps is not None else "")
        + f"). Of the remaining {len(sorted_episodes)} plausible candidate(s), estimated at most "
        f"{max_candidates_est} fit within cu_limit={cu_limit} (estimated {CU_MARGIN_PER_CANDIDATE} CU/candidate): "
        f"would attempt to quote {len(would_quote)}, {len(would_skip)} would remain CU-unquoted. "
        f"Naive (uncapped) diagnostic: of the top {naive_diagnostic['naive_top_n_actual_count']} candidates "
        f"ranked without the excess cap, {naive_diagnostic['naive_top_n_implausible_count']} would have exceeded "
        f"max_excess_bps={max_excess_bps}"
        + (
            f" (max {naive_diagnostic['naive_top_n_implausible_max_bps']})."
            if naive_diagnostic["naive_top_n_implausible_count"]
            else "."
        )
        + " This is an upper-bound estimate: real per-candidate cost can be lower "
        "(unsupported-quote-token, V2-gate-excluded, or V4-unresolvable candidates cost 0 CU) "
        "but never higher for a RESOLVED-pool candidate that reaches on-chain quoting."
    )

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "dry_run": True,
        "registry_file": str(registry_file),
        "cursor_file": str(cursor_file),
        "scanned_segments_count": len(new_segments),
        "scanned_segments": [rel for rel, _, _, _ in new_segments],
        "max_block_seen": max_block_seen,
        "episodes_count": len(all_episodes),
        "raw_candidate_ticks": raw_ticks,
        "stale_counterparty_ticks": stale_ticks,
        "pair_episode_counts": dict(pair_counts),
        "v4_breakdown": {
            "v4_episode_count": v4_count,
            "non_v4_episode_count": len(all_episodes) - v4_count,
        },
        "venue_combo_breakdown": dict(venue_counter),
        "max_excess_bps": max_excess_bps,
        "excluded_implausible_excess_count": excluded_implausible_count,
        "excluded_implausible_excess_max_bps": excluded_implausible_max_bps,
        "naive_diagnostic": naive_diagnostic,
        "cu_limit": cu_limit,
        "cu_margin_per_candidate_estimate": CU_MARGIN_PER_CANDIDATE,
        "dry_run_estimated_max_candidates": max_candidates_est,
        "dry_run_would_quote_count": len(would_quote),
        "dry_run_would_quote_episode_ids": [ep.get("episode_id") for ep in would_quote],
        "dry_run_would_skip_count": len(would_skip),
        "quoted_count": 0,
        "quoted_by_evidence_level": {},
        "net_positive_count": 0,
        "net_positive_sum_usdg": 0.0,
        "unquoted_count": len(would_skip),
        "unquoted_max_excess_bps": (
            round(max((ep.get("peak_excess_bps", 0.0) for ep in would_skip), default=0.0), 2)
            if would_skip
            else None
        ),
        "cu_consumed": 0,
        "evidence_level": "NOT_APPLICABLE_DRY_RUN",
        "summary": summary,
    }


def build_report(
    new_segments: List[Tuple[str, Path, int, Dict[str, Any]]],
    all_episodes: List[Dict[str, Any]],
    implausible_episodes: List[Dict[str, Any]],
    naive_diagnostic: Dict[str, Any],
    raw_ticks: int,
    stale_ticks: int,
    pair_counts: Dict[str, int],
    max_block_seen: int,
    quoted: List[Dict[str, Any]],
    unquoted: List[Dict[str, Any]],
    client: Any,
    cu_limit: int,
    max_excess_bps: float,
    registry_file: Path,
    cursor_file: Path,
) -> Dict[str, Any]:
    """unquoted here is strictly the CU-truncated tail of the PLAUSIBLE
    (<=max_excess_bps) ranking -- implausible_episodes (excluded from ranking
    entirely) is reported separately and must never be added to unquoted."""
    v4_count = sum(1 for ep in all_episodes if ep.get("is_v4"))
    venue_counter: Counter[str] = Counter(_venue_combo(ep) for ep in all_episodes)

    net_positive_records = [r for r in quoted if r.get("is_net_positive")]
    net_positive_count = len(net_positive_records)
    net_positive_sum_usdg = round(
        sum(r.get("net_profit_usdg") or 0.0 for r in net_positive_records), 6
    )

    evidence_counter: Counter[str] = Counter(
        (r.get("evidence_level") or r.get("status") or "UNKNOWN") for r in quoted
    )

    unquoted_max_excess = (
        round(max((ep.get("peak_excess_bps", 0.0) for ep in unquoted), default=0.0), 2)
        if unquoted
        else None
    )

    excluded_implausible_count = len(implausible_episodes)
    excluded_implausible_max_bps = (
        round(max(ep.get("peak_excess_bps", 0.0) for ep in implausible_episodes), 2)
        if implausible_episodes
        else None
    )

    cu_consumed = client.lane_cu_consumed

    summary = (
        f"Scanned {len(new_segments)} newly sealed segment(s), found {len(all_episodes)} episode(s) "
        f"(V4-involved: {v4_count}, non-V4: {len(all_episodes) - v4_count}). "
        f"{excluded_implausible_count} episode(s) excluded from ranking as implausible "
        f"(peak_excess_bps > max_excess_bps={max_excess_bps}"
        + (f", max among excluded={excluded_implausible_max_bps}" if excluded_implausible_max_bps is not None else "")
        + f"). Quoted {len(quoted)} plausible candidate(s) consuming {cu_consumed} of {cu_limit} CU budget; "
        f"{net_positive_count} net-positive totaling {net_positive_sum_usdg} USDG; "
        f"{len(unquoted)} CU-unquoted "
        f"(max peak_excess_bps={unquoted_max_excess if unquoted_max_excess is not None else 'N/A'}). "
        f"Naive (uncapped) diagnostic: of the top {naive_diagnostic['naive_top_n_actual_count']} candidates "
        f"ranked without the excess cap, {naive_diagnostic['naive_top_n_implausible_count']} would have exceeded "
        f"max_excess_bps={max_excess_bps}."
    )

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "dry_run": False,
        "registry_file": str(registry_file),
        "cursor_file": str(cursor_file),
        "scanned_segments_count": len(new_segments),
        "scanned_segments": [rel for rel, _, _, _ in new_segments],
        "max_block_seen": max_block_seen,
        "episodes_count": len(all_episodes),
        "raw_candidate_ticks": raw_ticks,
        "stale_counterparty_ticks": stale_ticks,
        "pair_episode_counts": dict(pair_counts),
        "v4_breakdown": {
            "v4_episode_count": v4_count,
            "non_v4_episode_count": len(all_episodes) - v4_count,
        },
        "venue_combo_breakdown": dict(venue_counter),
        "max_excess_bps": max_excess_bps,
        "excluded_implausible_excess_count": excluded_implausible_count,
        "excluded_implausible_excess_max_bps": excluded_implausible_max_bps,
        "naive_diagnostic": naive_diagnostic,
        "quoted_count": len(quoted),
        "quoted_by_evidence_level": dict(evidence_counter),
        "net_positive_count": net_positive_count,
        "net_positive_sum_usdg": net_positive_sum_usdg,
        "unquoted_count": len(unquoted),
        "unquoted_max_excess_bps": unquoted_max_excess,
        "cu_consumed": cu_consumed,
        "cu_limit": cu_limit,
        "evidence_level": dict(evidence_counter),
        "summary": summary,
    }


def run_incremental_hourly_rh_radar(
    cu_limit: int = 10000,
    raw_dir: Path = DEFAULT_RAW_DIR,
    registry_file: Path = REGISTRY_FILE,
    cursor_file: Path = DEFAULT_CURSOR_FILE,
    out_dir: Path = DEFAULT_HOURLY_DIR,
    dry_run: bool = False,
    max_freshness_blocks: int = 50,
    max_excess_bps: float = DEFAULT_MAX_EXCESS_BPS,
    client: Optional[Any] = None,
) -> Dict[str, Any]:
    print("=" * 72)
    print(f"  R14-RADARHOURLY: Incremental Hourly Two-Pool/Cross-Pool Radar (CU Limit: {cu_limit}, dry_run={dry_run})")
    print("=" * 72)

    cursor = load_cursor(cursor_file)
    processed_set: Dict[str, Any] = cursor.get("processed_segments", {})
    print(f"[*] Loaded cursor {cursor_file}: {len(processed_set)} segments already processed.")

    new_segments = find_newly_sealed_segments(raw_dir, processed_set)
    print(f"[*] Found {len(new_segments)} newly sealed, unprocessed segment file(s).")

    all_episodes, raw_ticks, stale_ticks, _duration_dist, pair_counts = scan_new_episodes(
        new_segments, registry_file, max_freshness_blocks=max_freshness_blocks
    )
    print(f"[✓] Scan complete: {len(all_episodes)} episode(s) detected from {raw_ticks} raw candidate tick(s) "
          f"({stale_ticks} stale-counterparty tick(s) excluded).")

    plausible_episodes, implausible_episodes = split_by_max_excess_bps(all_episodes, max_excess_bps)
    if implausible_episodes:
        print(
            f"[!] Excluded {len(implausible_episodes)} episode(s) with peak_excess_bps > "
            f"max_excess_bps={max_excess_bps} from ranking/quoting (implausible, not silently dropped -- "
            f"see excluded_implausible_excess_count/excluded_implausible_excess_max_bps in the report)."
        )
    sorted_episodes = sorted(plausible_episodes, key=lambda e: e.get("peak_excess_bps", 0.0), reverse=True)

    max_candidates_est = (cu_limit // CU_MARGIN_PER_CANDIDATE) if CU_MARGIN_PER_CANDIDATE > 0 else 0
    naive_diagnostic = compute_naive_implausible_diagnostic(all_episodes, max_candidates_est, max_excess_bps)

    prior_max_block = cursor.get("max_block_seen", 0)
    new_max_block = max([lb for _, _, lb, _ in new_segments], default=0)
    max_block_seen = max(prior_max_block, new_max_block)

    out_dir.mkdir(parents=True, exist_ok=True)
    now_iso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_path = out_dir / f"rh_radar_hourly_{now_iso}.json"

    if dry_run:
        # Zero RPC: no client is constructed, no cursor is advanced. Dry-run
        # is a pure read-only preview -- it must never consume the
        # "segment already processed" marking that a real run depends on,
        # or a subsequent real run pointed at the SAME cursor file would
        # silently see zero new segments to quote. (This is why --dry-run
        # against real production data must always be pointed at an
        # isolated --cursor path, never the production default; see the
        # CLI --help text and the task HANDOFF for this explicit caveat.)
        report = build_dry_run_report(
            new_segments=new_segments,
            all_episodes=all_episodes,
            sorted_episodes=sorted_episodes,
            implausible_episodes=implausible_episodes,
            naive_diagnostic=naive_diagnostic,
            raw_ticks=raw_ticks,
            stale_ticks=stale_ticks,
            pair_counts=pair_counts,
            max_block_seen=max_block_seen,
            cu_limit=cu_limit,
            max_excess_bps=max_excess_bps,
            registry_file=registry_file,
            cursor_file=cursor_file,
        )
    else:
        resolved_pools = load_resolved_pools(registry_file)
        active_client = client if client is not None else AlchemyAuditClient()
        quoted, unquoted = quote_new_episodes(
            sorted_episodes=sorted_episodes,
            client=active_client,
            resolved_pools=resolved_pools,
            cu_limit=cu_limit,
        )
        report = build_report(
            new_segments=new_segments,
            all_episodes=all_episodes,
            implausible_episodes=implausible_episodes,
            naive_diagnostic=naive_diagnostic,
            raw_ticks=raw_ticks,
            stale_ticks=stale_ticks,
            pair_counts=pair_counts,
            max_block_seen=max_block_seen,
            quoted=quoted,
            unquoted=unquoted,
            client=active_client,
            cu_limit=cu_limit,
            max_excess_bps=max_excess_bps,
            registry_file=registry_file,
            cursor_file=cursor_file,
        )

        # Only a real (non-dry-run) run advances the cursor: scanning newly
        # sealed segments is 0 CU regardless of quoting outcome, so -- like
        # stock_arb_hourly.py's Phase 1 -- every scanned segment is marked
        # processed once its episodes have been extracted, independent of
        # how many of those episodes actually got quoted this hour.
        for rel_path, _seg_path, _last_block, meta in new_segments:
            processed_set[rel_path] = meta
        cursor["processed_segments"] = processed_set
        cursor["max_block_seen"] = max_block_seen
        cursor["last_run_utc"] = datetime.now(timezone.utc).isoformat()
        save_cursor(cursor, cursor_file)

    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"[*] {report['summary']}")
    print(f"[*] Report written to {report_path}")
    print("=" * 72)

    report["report_path"] = str(report_path)
    return report


def main():
    parser = argparse.ArgumentParser(
        description="R14-RADARHOURLY: Incremental hourly two-pool/cross-pool arbitrage radar runner"
    )
    parser.add_argument("--cu-limit", type=int, default=10000, help="CU budget for this hourly run's quoting phase")
    parser.add_argument("--registry", type=str, default=str(REGISTRY_FILE), help="Path to pool_registry.json")
    parser.add_argument("--raw-dir", type=str, default=str(DEFAULT_RAW_DIR), help="Path to raw_capture directory")
    parser.add_argument("--cursor", type=str, default=str(DEFAULT_CURSOR_FILE), help="Path to cursor JSON file")
    parser.add_argument("--out-dir", type=str, default=str(DEFAULT_HOURLY_DIR), help="Directory to write hourly report JSON into")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Zero-RPC preview: scan and rank candidates only, never quote. "
            "Never advances --cursor. When pointed at real production data, "
            "--out-dir and --cursor MUST be isolated paths distinct from the "
            "production defaults, since dry-run writes a real (if read-only) "
            "report file."
        ),
    )
    parser.add_argument("--max-freshness-blocks", type=int, default=50, help="Counterparty tick freshness window in blocks")
    parser.add_argument(
        "--max-excess-bps",
        type=float,
        default=DEFAULT_MAX_EXCESS_BPS,
        help=(
            "Episodes with peak_excess_bps above this are excluded from ranking/quoting "
            "as implausible (starved-pool artifacts), counted separately in the report "
            "(excluded_implausible_excess_count/_max_bps), never silently dropped. "
            f"Default {DEFAULT_MAX_EXCESS_BPS}."
        ),
    )
    args = parser.parse_args()

    run_incremental_hourly_rh_radar(
        cu_limit=args.cu_limit,
        raw_dir=Path(args.raw_dir),
        registry_file=Path(args.registry),
        cursor_file=Path(args.cursor),
        out_dir=Path(args.out_dir),
        dry_run=args.dry_run,
        max_freshness_blocks=args.max_freshness_blocks,
        max_excess_bps=args.max_excess_bps,
    )


if __name__ == "__main__":
    main()
