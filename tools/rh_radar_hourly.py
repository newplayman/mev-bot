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

R14-LIQRANK follow-up ("liquidity-proxy ranking guard"): the excess-bps cap
above bounds the WORST mispricing quoted, but does nothing about the
composition of what remains -- the resident radar's first cold-start run
against real production data (reports/audit8/rh_radar/hourly/
rh_radar_hourly_20260924T190533Z.json) ranked its 693,730 <=max_excess_bps
candidates by peak_excess_bps alone and quoted 167 of them (155 V4_EXACT +
12 UNSUPPORTED_V2_LOW_LIQUIDITY) for net_positive_count=0 -- an independent
V4-full-coverage tail re-run separately showed 1,976 already-quoted tail
episodes at net_positive_count=0 (median net_profit_usdg=-25.06,
1,975/1,976 a uniswap_v4-uniswap_v4 pair), i.e. the exact same failure mode:
peak_excess_bps-only ranking lets starved/near-dead pools crowd out real
opportunity. tools/pool_liquidity_proxy.py computes a zero-RPC USD-notional
trading-volume proxy per pool from already-captured raw_capture Swap
events; --min-pool-usd-volume additionally requires
min(pool_a_usd_volume, pool_b_usd_volume) >= threshold before an episode
enters the ranking/quoting queue, counted separately from the excess-bps
cap's own exclusions (excluded_liquidity_filtered_count /
excluded_liquidity_filtered_max_bps), never conflated with unquoted_count
or excluded_implausible_excess_count.

DEFAULT_MIN_POOL_USD_VOLUME parameter rationale: computed by running the
liquidity proxy over the 445 distinct pools referenced across three real
comparison sets -- T3000's 422 net_profit_usdg>0 sampled episodes (total
net_profit_usdg=1,062.804385), the V4CAP-partial run's 1,976 already-quoted
tail episodes (net_positive_count=0, the "garbage" cohort above), and this
tool's own reproduced top-167 cold-start candidates (see task record for
the exact reproduction method: re-running the unmodified
radar_full_scanner.scan_episodes() over the same raw_dir/registry the
production report used, since the report itself does not persist
per-episode detail -- exactly the gap R14-LIQRANK requirement 3 below
closes going forward). At threshold=2,800.61 USD: T3000 net-positive-profit
retained = 1,060.724525 / 1,062.804385 = 99.8043% (419/422 episodes kept);
V4CAP-tail-garbage excluded = 1,975/1,976 = 99.9494%; of the reproduced
top-167 cold-start candidates, only 1 remains. This is the STRICTEST
threshold (of those tested, at 100 USD granularity around the observed
data) that keeps T3000 net-positive-profit-retained >= 95%: a real cluster
of 7 T3000 episodes shares a common pool with usd_volume=2,800.6131 exactly
(episode ep-cp-70815247-160505 and 6 siblings, together 11.85% of T3000's
total net profit) -- any threshold above that value drops
profit-retained-fraction to 87.96% (thr=3,000) and eventually 47.17%
(thr>=9,500), a sharp real-data cliff rather than a hand-picked round
number. This is a parameter choice made from the evidence available when
it was set, not an immutable constant; --min-pool-usd-volume overrides it
per run, and DEGENERATE small-n strata (if any comparison group's kept
count falls below 10) must be flagged, not silently averaged in, if this
rationale is ever recomputed.

R14-LIQRANK follow-up ("monthly CU-budget guard"): AlchemyAuditClient's free
tier caps monthly compute-unit (CU) consumption; --monthly-cu-guard-pct
(default 55) reads reports/audit8/RPC_REQUEST_AUDIT.jsonl's cu_cost field,
sums entries whose timestamp_utc falls in the current UTC calendar month,
linearly extrapolates that month-to-date sum to the full month by
(days_in_month / days_elapsed_so_far), and -- ONLY if that extrapolation
exceeds monthly_cu_guard_pct% of the free tier's 30,000,000 CU/month --
forces this run's effective cu_limit down to 10,000 regardless of
--cu-limit, recording guard_triggered=true and the extrapolated value in
the report. If the audit log cannot be read (missing/malformed), the guard
records status="UNKNOWN" and explicitly does NOT downgrade cu_limit --
"cannot verify the budget" is not treated as "over budget" (see
compute_monthly_cu_guard()).

R14-LIQRANK follow-up ("persisted episode detail"): prior to this task, an
hourly report's `quoted_by_evidence_level` / `net_positive_count` etc. were
pure aggregates -- there was no way to reconstruct which specific episodes
were quoted, filtered, or unquoted after the fact (see the top-167
reproduction rationale above -- this exact gap is why that reproduction was
necessary at all). Every report (dry-run and real) now persists
`episode_details` with one slim record per episode
(episode_id/pool_a/pool_b/venue_a/venue_b/peak_excess_bps/status/
gross_profit_usdg/net_profit_usdg/evidence_level/is_net_positive) bucketed
by disposition (quoted/unquoted/implausible_excess/liquidity_filtered or
their would_* dry-run equivalents), via episode_detail_record().
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import tempfile
from collections import Counter
from calendar import monthrange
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
from tools.pool_liquidity_proxy import (
    DEFAULT_STATE_FILE as DEFAULT_LIQUIDITY_STATE_FILE,
    apply_segment_files,
    load_state as load_liquidity_state,
    min_pool_usd_volume_for_episode,
    save_state as save_liquidity_state,
)

DEFAULT_CURSOR_FILE = ROOT / "data" / "rh_radar_cursor.json"
DEFAULT_HOURLY_DIR = ROOT / "reports" / "audit8" / "rh_radar" / "hourly"
DEFAULT_RPC_AUDIT_FILE = ROOT / "reports" / "audit8" / "RPC_REQUEST_AUDIT.jsonl"

CURSOR_SCHEMA_VERSION = "ats-rh-radar-cursor/1.0"
REPORT_SCHEMA_VERSION = "ats-rh-radar-hourly/1.1"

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

# Liquidity-proxy ranking guard (R14-LIQRANK). See module docstring
# "DEFAULT_MIN_POOL_USD_VOLUME parameter rationale" for the exact real-data
# derivation (T3000/V4CAP/top-167 comparison, 99.8043% profit-retained /
# 99.9494% garbage-excluded at this value). Overridable via
# --min-pool-usd-volume; same "configurable filter threshold, not a market
# literal" status as DEFAULT_MAX_EXCESS_BPS above.
DEFAULT_MIN_POOL_USD_VOLUME = 2800.61

# Monthly CU-budget guard (R14-LIQRANK). See module docstring "monthly
# CU-budget guard" section. AlchemyAuditClient's documented free-tier
# monthly compute-unit allowance; not fetched at runtime (no importable
# accessor exists for it), used only as the guard's denominator.
MONTHLY_FREE_TIER_CU = 30_000_000.0
DEFAULT_MONTHLY_CU_GUARD_PCT = 55.0
# The cu_limit the guard forces this run down to when it trips. Distinct
# from CU_MARGIN_PER_CANDIDATE (per-candidate cost) -- this is a whole-run
# budget ceiling, matching this tool's own --cu-limit default.
GUARD_FORCED_CU_LIMIT = 10000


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


def split_by_min_pool_usd_volume(
    episodes: List[Dict[str, Any]],
    liquidity_state: Dict[str, Any],
    min_pool_usd_volume: float,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Splits (already excess-cap-filtered) episodes into (liquidity_ok,
    liquidity_filtered) by min(pool_a_usd_volume, pool_b_usd_volume) >=
    min_pool_usd_volume, using tools.pool_liquidity_proxy's zero-RPC USD
    volume proxy. Kept as a SEPARATE split from split_by_max_excess_bps so
    the two exclusion causes are never conflated in the report (see
    excluded_liquidity_filtered_count/_max_bps vs
    excluded_implausible_excess_count/_max_bps).
    """
    ok: List[Dict[str, Any]] = []
    filtered: List[Dict[str, Any]] = []
    for ep in episodes:
        if min_pool_usd_volume_for_episode(liquidity_state, ep) >= min_pool_usd_volume:
            ok.append(ep)
        else:
            filtered.append(ep)
    return ok, filtered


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


def compute_monthly_cu_guard(
    rpc_audit_path: Path,
    now_utc: datetime,
    guard_pct: float,
    monthly_free_tier_cu: float = MONTHLY_FREE_TIER_CU,
) -> Dict[str, Any]:
    """
    Reads rpc_audit_path (JSONL, one RPC request record per line, each with
    a "timestamp_utc" ISO8601 string and a numeric "cu_cost" field -- the
    exact shape tools.alchemy_audit_client.AlchemyAuditClient already
    writes to reports/audit8/RPC_REQUEST_AUDIT.jsonl), sums cu_cost for
    every record whose timestamp_utc falls in the same UTC calendar month
    as now_utc, and linearly extrapolates that month-to-date sum to the
    full month via (days_in_month / days_elapsed_so_far) -- days_elapsed
    counted as now_utc.day (so day 1 of the month uses a 1-day basis, the
    simplest linear reading of "已过天数", not a special-cased average).

    Returns a dict with status "OK" or "UNKNOWN". "UNKNOWN" is returned
    ONLY when rpc_audit_path cannot be read at all (missing file, not a
    file, or a JSON/IO error reading it) or contains not a single line this
    function could parse a (timestamp_utc, cu_cost) pair from -- per this
    task's explicit rule, an unreadable audit log must never be treated as
    "over budget" (guard_triggered is always False when status="UNKNOWN").
    Individual malformed LINES within an otherwise-readable file are simply
    skipped (ordinary data hygiene, not a reason to abandon the whole
    computation).
    """
    path = Path(rpc_audit_path)
    if not path.is_file():
        return {
            "status": "UNKNOWN",
            "reason": f"RPC_REQUEST_AUDIT.jsonl not found at {path}",
            "guard_pct": guard_pct,
            "guard_triggered": False,
            "month_to_date_cu": None,
            "days_elapsed": None,
            "days_in_month": None,
            "extrapolated_month_cu": None,
            "threshold_cu": None,
        }

    month_to_date_cu = 0.0
    lines_parsed = 0
    lines_seen = 0
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                lines_seen += 1
                try:
                    rec = json.loads(line)
                    ts_raw = rec.get("timestamp_utc")
                    cu_cost = rec.get("cu_cost")
                    if ts_raw is None or cu_cost is None:
                        continue
                    ts = datetime.fromisoformat(ts_raw)
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    if ts.year == now_utc.year and ts.month == now_utc.month:
                        month_to_date_cu += float(cu_cost)
                    lines_parsed += 1
                except Exception:
                    continue
    except Exception as e:
        return {
            "status": "UNKNOWN",
            "reason": f"Error reading {path}: {e}",
            "guard_pct": guard_pct,
            "guard_triggered": False,
            "month_to_date_cu": None,
            "days_elapsed": None,
            "days_in_month": None,
            "extrapolated_month_cu": None,
            "threshold_cu": None,
        }

    if lines_seen > 0 and lines_parsed == 0:
        return {
            "status": "UNKNOWN",
            "reason": f"{path} contains {lines_seen} line(s) but none had a parseable "
                      f"(timestamp_utc, cu_cost) pair",
            "guard_pct": guard_pct,
            "guard_triggered": False,
            "month_to_date_cu": None,
            "days_elapsed": None,
            "days_in_month": None,
            "extrapolated_month_cu": None,
            "threshold_cu": None,
        }

    days_in_month = monthrange(now_utc.year, now_utc.month)[1]
    days_elapsed = max(1, now_utc.day)
    extrapolated_month_cu = month_to_date_cu * (days_in_month / days_elapsed)
    threshold_cu = (guard_pct / 100.0) * monthly_free_tier_cu
    guard_triggered = extrapolated_month_cu > threshold_cu

    return {
        "status": "OK",
        "reason": None,
        "guard_pct": guard_pct,
        "guard_triggered": guard_triggered,
        "month_to_date_cu": month_to_date_cu,
        "days_elapsed": days_elapsed,
        "days_in_month": days_in_month,
        "extrapolated_month_cu": extrapolated_month_cu,
        "threshold_cu": threshold_cu,
        "monthly_free_tier_cu": monthly_free_tier_cu,
        "lines_parsed": lines_parsed,
    }


def episode_detail_record(ep: Dict[str, Any]) -> Dict[str, Any]:
    """
    Slim, audit-oriented per-episode record persisted into every report
    (see module docstring "persisted episode detail"). Includes every field
    this task's brief explicitly names (episode_id/pools/venues/
    peak_excess/status/gross/net/evidence_level) plus is_net_positive.
    Missing fields (e.g. an episode that was never quoted has no
    gross_profit_usdg) are recorded as None, never fabricated.
    """
    return {
        "episode_id": ep.get("episode_id"),
        "pool_a": ep.get("pool_a"),
        "pool_b": ep.get("pool_b"),
        "venue_a": ep.get("venue_a"),
        "venue_b": ep.get("venue_b"),
        "peak_excess_bps": ep.get("peak_excess_bps"),
        "status": ep.get("status"),
        "gross_profit_usdg": ep.get("gross_profit_usdg"),
        "net_profit_usdg": ep.get("net_profit_usdg"),
        "evidence_level": ep.get("evidence_level"),
        "is_net_positive": ep.get("is_net_positive"),
    }


def episode_details_list(episodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [episode_detail_record(ep) for ep in episodes]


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
    liquidity_filtered_episodes: List[Dict[str, Any]],
    naive_diagnostic: Dict[str, Any],
    raw_ticks: int,
    stale_ticks: int,
    pair_counts: Dict[str, int],
    max_block_seen: int,
    cu_limit: int,
    max_excess_bps: float,
    min_pool_usd_volume: float,
    cu_guard: Dict[str, Any],
    registry_file: Path,
    cursor_file: Path,
    liquidity_state_file: Path,
) -> Dict[str, Any]:
    """Zero-RPC preview report. Never calls execute_precision_quotes() or any
    client method; the "would-quote" split below is an ESTIMATE derived from
    CU_MARGIN_PER_CANDIDATE, not an observed cost. sorted_episodes here is
    already the max-excess-bps-filtered, min-pool-usd-volume-filtered,
    descending-peak_excess_bps ranking (see run_incremental_hourly_rh_radar);
    implausible_episodes and liquidity_filtered_episodes are the two
    excluded tails, reported separately, never merged into would_skip."""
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

    excluded_liquidity_filtered_count = len(liquidity_filtered_episodes)
    excluded_liquidity_filtered_max_bps = (
        round(max(ep.get("peak_excess_bps", 0.0) for ep in liquidity_filtered_episodes), 2)
        if liquidity_filtered_episodes
        else None
    )

    summary = (
        f"DRY-RUN (zero RPC): scanned {len(new_segments)} newly sealed segment(s), "
        f"found {len(all_episodes)} episode(s) (V4-involved: {v4_count}, non-V4: {len(all_episodes) - v4_count}). "
        f"{excluded_implausible_count} episode(s) excluded from ranking as implausible "
        f"(peak_excess_bps > max_excess_bps={max_excess_bps}"
        + (f", max among excluded={excluded_implausible_max_bps}" if excluded_implausible_max_bps is not None else "")
        + f"). {excluded_liquidity_filtered_count} episode(s) excluded as liquidity-filtered "
        f"(min(pool_a_usd_volume, pool_b_usd_volume) < min_pool_usd_volume={min_pool_usd_volume}"
        + (f", max peak_excess_bps among excluded={excluded_liquidity_filtered_max_bps}"
           if excluded_liquidity_filtered_max_bps is not None else "")
        + f"). Of the remaining {len(sorted_episodes)} candidate(s), estimated at most "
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
        "but never higher for a RESOLVED-pool candidate that reaches on-chain quoting. "
        f"Monthly CU guard status={cu_guard.get('status')}"
        + (
            f" (extrapolated_month_cu={cu_guard.get('extrapolated_month_cu'):.0f} vs "
            f"threshold_cu={cu_guard.get('threshold_cu'):.0f}, guard_triggered={cu_guard.get('guard_triggered')})."
            if cu_guard.get("status") == "OK"
            else f" ({cu_guard.get('reason')}); cu_limit not downgraded."
        )
    )

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "dry_run": True,
        "registry_file": str(registry_file),
        "cursor_file": str(cursor_file),
        "liquidity_state_file": str(liquidity_state_file),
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
        "min_pool_usd_volume": min_pool_usd_volume,
        "excluded_liquidity_filtered_count": excluded_liquidity_filtered_count,
        "excluded_liquidity_filtered_max_bps": excluded_liquidity_filtered_max_bps,
        "naive_diagnostic": naive_diagnostic,
        "cu_limit": cu_limit,
        "cu_margin_per_candidate_estimate": CU_MARGIN_PER_CANDIDATE,
        "monthly_cu_guard": cu_guard,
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
        "episode_details": {
            "would_quote": episode_details_list(would_quote),
            "would_skip_cu": episode_details_list(would_skip),
            "implausible_excess": episode_details_list(implausible_episodes),
            "liquidity_filtered": episode_details_list(liquidity_filtered_episodes),
        },
        "summary": summary,
    }


def build_report(
    new_segments: List[Tuple[str, Path, int, Dict[str, Any]]],
    all_episodes: List[Dict[str, Any]],
    implausible_episodes: List[Dict[str, Any]],
    liquidity_filtered_episodes: List[Dict[str, Any]],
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
    min_pool_usd_volume: float,
    cu_guard: Dict[str, Any],
    registry_file: Path,
    cursor_file: Path,
    liquidity_state_file: Path,
) -> Dict[str, Any]:
    """unquoted here is strictly the CU-truncated tail of the ranked
    (<=max_excess_bps AND >=min_pool_usd_volume) queue -- implausible_episodes
    and liquidity_filtered_episodes (each excluded from ranking entirely, for
    a different reason) are reported separately and must never be folded
    into unquoted."""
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

    excluded_liquidity_filtered_count = len(liquidity_filtered_episodes)
    excluded_liquidity_filtered_max_bps = (
        round(max(ep.get("peak_excess_bps", 0.0) for ep in liquidity_filtered_episodes), 2)
        if liquidity_filtered_episodes
        else None
    )

    cu_consumed = client.lane_cu_consumed

    summary = (
        f"Scanned {len(new_segments)} newly sealed segment(s), found {len(all_episodes)} episode(s) "
        f"(V4-involved: {v4_count}, non-V4: {len(all_episodes) - v4_count}). "
        f"{excluded_implausible_count} episode(s) excluded from ranking as implausible "
        f"(peak_excess_bps > max_excess_bps={max_excess_bps}"
        + (f", max among excluded={excluded_implausible_max_bps}" if excluded_implausible_max_bps is not None else "")
        + f"). {excluded_liquidity_filtered_count} episode(s) excluded as liquidity-filtered "
        f"(min pool usd volume < {min_pool_usd_volume}"
        + (f", max peak_excess_bps among excluded={excluded_liquidity_filtered_max_bps}"
           if excluded_liquidity_filtered_max_bps is not None else "")
        + f"). Quoted {len(quoted)} candidate(s) consuming {cu_consumed} of {cu_limit} CU budget; "
        f"{net_positive_count} net-positive totaling {net_positive_sum_usdg} USDG; "
        f"{len(unquoted)} CU-unquoted "
        f"(max peak_excess_bps={unquoted_max_excess if unquoted_max_excess is not None else 'N/A'}). "
        f"Naive (uncapped) diagnostic: of the top {naive_diagnostic['naive_top_n_actual_count']} candidates "
        f"ranked without the excess cap, {naive_diagnostic['naive_top_n_implausible_count']} would have exceeded "
        f"max_excess_bps={max_excess_bps}. "
        f"Monthly CU guard status={cu_guard.get('status')}"
        + (
            f" (extrapolated_month_cu={cu_guard.get('extrapolated_month_cu'):.0f} vs "
            f"threshold_cu={cu_guard.get('threshold_cu'):.0f}, guard_triggered={cu_guard.get('guard_triggered')})."
            if cu_guard.get("status") == "OK"
            else f" ({cu_guard.get('reason')}); cu_limit not downgraded."
        )
    )

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "dry_run": False,
        "registry_file": str(registry_file),
        "cursor_file": str(cursor_file),
        "liquidity_state_file": str(liquidity_state_file),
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
        "min_pool_usd_volume": min_pool_usd_volume,
        "excluded_liquidity_filtered_count": excluded_liquidity_filtered_count,
        "excluded_liquidity_filtered_max_bps": excluded_liquidity_filtered_max_bps,
        "naive_diagnostic": naive_diagnostic,
        "quoted_count": len(quoted),
        "quoted_by_evidence_level": dict(evidence_counter),
        "net_positive_count": net_positive_count,
        "net_positive_sum_usdg": net_positive_sum_usdg,
        "unquoted_count": len(unquoted),
        "unquoted_max_excess_bps": unquoted_max_excess,
        "cu_consumed": cu_consumed,
        "cu_limit": cu_limit,
        "monthly_cu_guard": cu_guard,
        "evidence_level": dict(evidence_counter),
        "episode_details": {
            "quoted": episode_details_list(quoted),
            "unquoted": episode_details_list(unquoted),
            "implausible_excess": episode_details_list(implausible_episodes),
            "liquidity_filtered": episode_details_list(liquidity_filtered_episodes),
        },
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
    min_pool_usd_volume: float = DEFAULT_MIN_POOL_USD_VOLUME,
    liquidity_state_file: Path = DEFAULT_LIQUIDITY_STATE_FILE,
    monthly_cu_guard_pct: float = DEFAULT_MONTHLY_CU_GUARD_PCT,
    rpc_audit_file: Path = DEFAULT_RPC_AUDIT_FILE,
    client: Optional[Any] = None,
    guard_now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """guard_now_utc: injectable "current time" for the monthly CU guard's
    month-to-date/extrapolation computation ONLY (defaults to real
    datetime.now(timezone.utc) when None). Does not affect the report's own
    timestamp_utc field or any cursor/state timestamps -- exists solely so
    tests can exercise the guard's month-boundary/extrapolation arithmetic
    deterministically, independent of the real wall-clock date."""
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

    # R14-LIQRANK: liquidity-proxy ranking guard. resolved_pools is needed
    # here (moved up from the former real-run-only branch) purely to apply
    # this hour's new_segments to a WORKING COPY of the liquidity state --
    # never persisted in dry-run, mirroring the cursor's own
    # dry-run-never-advances rule, but still giving dry-run an accurate,
    # up-to-date liquidity view rather than a stale one.
    resolved_pools = load_resolved_pools(registry_file)
    liquidity_state = load_liquidity_state(liquidity_state_file)
    working_liquidity_state = copy.deepcopy(liquidity_state)
    apply_segment_files(
        [seg_path for _rel, seg_path, _lb, _meta in new_segments],
        resolved_pools,
        working_liquidity_state,
    )

    liquidity_ok_episodes, liquidity_filtered_episodes = split_by_min_pool_usd_volume(
        plausible_episodes, working_liquidity_state, min_pool_usd_volume
    )
    if liquidity_filtered_episodes:
        print(
            f"[!] Excluded {len(liquidity_filtered_episodes)} episode(s) with "
            f"min(pool_a_usd_volume, pool_b_usd_volume) < min_pool_usd_volume={min_pool_usd_volume} "
            f"from ranking/quoting (liquidity-filtered, not silently dropped -- see "
            f"excluded_liquidity_filtered_count/excluded_liquidity_filtered_max_bps in the report)."
        )

    sorted_episodes = sorted(liquidity_ok_episodes, key=lambda e: e.get("peak_excess_bps", 0.0), reverse=True)

    # R14-LIQRANK: monthly CU-budget guard. Computed unconditionally (dry-run
    # or real) since it is a pure read of rpc_audit_file, zero RPC either
    # way; only the EFFECT (forcing cu_limit down) matters for dry-run vs
    # real, and both branches below use effective_cu_limit consistently.
    effective_now_utc = guard_now_utc if guard_now_utc is not None else datetime.now(timezone.utc)
    cu_guard = compute_monthly_cu_guard(rpc_audit_file, effective_now_utc, monthly_cu_guard_pct)
    effective_cu_limit = cu_limit
    if cu_guard.get("status") == "OK" and cu_guard.get("guard_triggered"):
        effective_cu_limit = min(cu_limit, GUARD_FORCED_CU_LIMIT)
        print(
            f"[!] Monthly CU guard TRIGGERED: extrapolated_month_cu={cu_guard['extrapolated_month_cu']:.0f} "
            f"> threshold_cu={cu_guard['threshold_cu']:.0f} ({monthly_cu_guard_pct}% of "
            f"{MONTHLY_FREE_TIER_CU:.0f} CU free tier). cu_limit forced from {cu_limit} to {effective_cu_limit}."
        )
    elif cu_guard.get("status") == "UNKNOWN":
        print(f"[!] Monthly CU guard status UNKNOWN ({cu_guard.get('reason')}); cu_limit NOT downgraded.")

    max_candidates_est = (
        effective_cu_limit // CU_MARGIN_PER_CANDIDATE
    ) if CU_MARGIN_PER_CANDIDATE > 0 else 0
    naive_diagnostic = compute_naive_implausible_diagnostic(all_episodes, max_candidates_est, max_excess_bps)

    prior_max_block = cursor.get("max_block_seen", 0)
    new_max_block = max([lb for _, _, lb, _ in new_segments], default=0)
    max_block_seen = max(prior_max_block, new_max_block)

    out_dir.mkdir(parents=True, exist_ok=True)
    now_iso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_path = out_dir / f"rh_radar_hourly_{now_iso}.json"

    if dry_run:
        # Zero RPC: no client is constructed, no cursor is advanced, and
        # liquidity_state on disk is left untouched (only the in-memory
        # working_liquidity_state copy above was used for this preview's
        # filtering). Dry-run is a pure read-only preview -- it must never
        # consume the "segment already processed" marking that a real run
        # depends on, or a subsequent real run pointed at the SAME cursor
        # file would silently see zero new segments to quote. (This is why
        # --dry-run against real production data must always be pointed at
        # isolated --cursor/--liquidity-state paths, never the production
        # defaults; see the CLI --help text and the task HANDOFF for this
        # explicit caveat.)
        report = build_dry_run_report(
            new_segments=new_segments,
            all_episodes=all_episodes,
            sorted_episodes=sorted_episodes,
            implausible_episodes=implausible_episodes,
            liquidity_filtered_episodes=liquidity_filtered_episodes,
            naive_diagnostic=naive_diagnostic,
            raw_ticks=raw_ticks,
            stale_ticks=stale_ticks,
            pair_counts=pair_counts,
            max_block_seen=max_block_seen,
            cu_limit=effective_cu_limit,
            max_excess_bps=max_excess_bps,
            min_pool_usd_volume=min_pool_usd_volume,
            cu_guard=cu_guard,
            registry_file=registry_file,
            cursor_file=cursor_file,
            liquidity_state_file=liquidity_state_file,
        )
    else:
        active_client = client if client is not None else AlchemyAuditClient()
        quoted, unquoted = quote_new_episodes(
            sorted_episodes=sorted_episodes,
            client=active_client,
            resolved_pools=resolved_pools,
            cu_limit=effective_cu_limit,
        )
        report = build_report(
            new_segments=new_segments,
            all_episodes=all_episodes,
            implausible_episodes=implausible_episodes,
            liquidity_filtered_episodes=liquidity_filtered_episodes,
            naive_diagnostic=naive_diagnostic,
            raw_ticks=raw_ticks,
            stale_ticks=stale_ticks,
            pair_counts=pair_counts,
            max_block_seen=max_block_seen,
            quoted=quoted,
            unquoted=unquoted,
            client=active_client,
            cu_limit=effective_cu_limit,
            max_excess_bps=max_excess_bps,
            min_pool_usd_volume=min_pool_usd_volume,
            cu_guard=cu_guard,
            registry_file=registry_file,
            cursor_file=cursor_file,
            liquidity_state_file=liquidity_state_file,
        )

        # Only a real (non-dry-run) run advances the cursor or persists
        # liquidity_state: scanning newly sealed segments is 0 CU regardless
        # of quoting outcome, so -- like stock_arb_hourly.py's Phase 1 --
        # every scanned segment is marked processed once its episodes have
        # been extracted, independent of how many of those episodes
        # actually got quoted this hour. liquidity_state is committed from
        # the SAME working_liquidity_state used for this run's filtering
        # (not recomputed), so its processed_segments cursor and this run's
        # filtering decision are always consistent with each other.
        for rel_path, _seg_path, _last_block, meta in new_segments:
            processed_set[rel_path] = meta
        cursor["processed_segments"] = processed_set
        cursor["max_block_seen"] = max_block_seen
        cursor["last_run_utc"] = datetime.now(timezone.utc).isoformat()
        save_cursor(cursor, cursor_file)
        save_liquidity_state(working_liquidity_state, liquidity_state_file)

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
            "Never advances --cursor or --liquidity-state. When pointed at "
            "real production data, --out-dir, --cursor, and --liquidity-state "
            "MUST be isolated paths distinct from the production defaults, "
            "since dry-run writes a real (if read-only) report file."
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
    parser.add_argument(
        "--min-pool-usd-volume",
        type=float,
        default=DEFAULT_MIN_POOL_USD_VOLUME,
        help=(
            "Episodes whose min(pool_a_usd_volume, pool_b_usd_volume) -- a zero-RPC USD "
            "trading-volume proxy from tools.pool_liquidity_proxy -- falls below this are "
            "excluded from ranking/quoting as liquidity-filtered, counted separately "
            "(excluded_liquidity_filtered_count/_max_bps), never silently dropped or "
            "conflated with the excess-bps cap's own exclusions. "
            f"Default {DEFAULT_MIN_POOL_USD_VOLUME} (see module docstring "
            "'DEFAULT_MIN_POOL_USD_VOLUME parameter rationale')."
        ),
    )
    parser.add_argument(
        "--liquidity-state",
        type=str,
        default=str(DEFAULT_LIQUIDITY_STATE_FILE),
        help="Path to the pool-liquidity-proxy state JSON file (see tools/pool_liquidity_proxy.py).",
    )
    parser.add_argument(
        "--monthly-cu-guard-pct",
        type=float,
        default=DEFAULT_MONTHLY_CU_GUARD_PCT,
        help=(
            "If the current month's RPC_REQUEST_AUDIT.jsonl CU consumption, linearly "
            "extrapolated to month-end, exceeds this percent of the free tier's "
            f"{MONTHLY_FREE_TIER_CU:.0f} CU/month, this run's effective cu_limit is forced "
            f"down to {GUARD_FORCED_CU_LIMIT} regardless of --cu-limit. If the audit log "
            "cannot be read, guard status is UNKNOWN and cu_limit is NOT downgraded. "
            f"Default {DEFAULT_MONTHLY_CU_GUARD_PCT}."
        ),
    )
    parser.add_argument(
        "--rpc-audit-file",
        type=str,
        default=str(DEFAULT_RPC_AUDIT_FILE),
        help="Path to RPC_REQUEST_AUDIT.jsonl used by the monthly CU guard.",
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
        min_pool_usd_volume=args.min_pool_usd_volume,
        liquidity_state_file=Path(args.liquidity_state),
        monthly_cu_guard_pct=args.monthly_cu_guard_pct,
        rpc_audit_file=Path(args.rpc_audit_file),
    )


if __name__ == "__main__":
    main()
