#!/usr/bin/env python3
"""
tools/rh_radar_hourly.py: R14-RADARHOURLY -- Incremental Hourly Radar for the
Robinhood Two-Pool / Cross-Pool Arbitrage Domain.

Sibling tool to tools/stock_arb_hourly.py (same overall skeleton: cursor over
processed segments, scan-then-quote split, CU-budget-bounded quoting, dynamic
report assembly with zero pre-baked conclusions), but targets the two-pool /
cross-pool opportunity domain covered by tools/radar_full_scanner.py instead
of the Robinhood-stock-token domain.

Hard constraint for this task (R14-RADARHOURLY): tools/radar_full_scanner.py
MUST NOT be modified. Every piece of scanning/quoting logic reused from it is
imported, never copy-pasted-and-diverged. Where radar_full_scanner.py has no
importable building block for something this tool needs (see
load_resolved_pools() below), a small independent function is written here
instead, with a comment explaining why it duplicates rather than imports.

R15-DETAILS review follow-up, explicit exception: reviewer-directed follow-up
work on episode_detail_record() needed amount_in_raw and eth_price/
eth_price_source, both of which were already local variables inside
radar_full_scanner.py's execute_precision_quotes() but were never attached to
its returned cand_res dict. Recovering them without a new RPC call was not
possible from rh_radar_hourly.py alone, so radar_full_scanner.py received a
small, purely additive change there (four `cand_res["..."] = <already-
computed local>` assignments -- see execute_precision_quotes()'s own
R15-DETAILS comments) -- no scanning/quoting control flow, RPC call, or
computed value changed. This is the one deliberate exception to the "MUST NOT
be modified" rule above; it is called out here rather than silently narrowing
that rule's scope.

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

R15-RADARFIX ("insufficient CU reservation" + "cross-workspace CU ledger"):
two fixes to resident production defects.
(a) The static CU_MARGIN_PER_CANDIDATE (72 CU) reservation quote_new_
episodes() used to gate quoting understated real per-candidate cost
(observed production ratios up to ~230 CU/candidate, and one run
overshot cu_limit outright: cu_consumed=16244 > cu_limit=15000, see
rh_radar_hourly_20260925T025256Z.json). quote_new_episodes() now reserves
max(CU_MARGIN_PER_CANDIDATE floor, empirical_mean_cu_per_candidate *
DEFAULT_CU_RESERVE_SAFETY_MARGIN) before EACH candidate, where
empirical_mean_cu_per_candidate prefers this run's own running
cu_consumed/quoted-so-far average (once available) and falls back to the
mean of recent real hourly reports' own ratios for a cold start -- see
estimate_cu_reserve_per_candidate() and load_recent_cu_per_candidate_
samples(). Every report now persists cu_reserve_estimate (source/sample_n/
empirical_mean_cu_per_candidate/reserve_cu) for audit visibility into what
gated this run's truncation.
(b) compute_monthly_cu_guard() previously read only THIS workspace's own
--rpc-audit-file, undercounting a physical Alchemy key's true month-to-date
usage whenever the same key was also used from a different checkout/
worktree on this machine (a real, observed pattern -- see
tools/cu_ledger.py and tools/cu_ledger_backfill.py). The guard now
additionally consults a shared, flock-guarded, cross-workspace ledger
(tools/cu_ledger.py, keyed by the key's ENVIRONMENT-VARIABLE NAME, e.g.
"ATS_ALCHEMY_KEY1" -- never the key value) when --cu-ledger-file/
--cu-ledger-key-env are configured, taking max(ledger_month_to_date_cu,
single_file_month_to_date_cu) so an incomplete ledger can only correct the
single-file figure upward, never down. Every guard result and report now
carries ledger_status ("NOT_CONFIGURED" / "MISSING" / "ERROR" / "OK") so a
reader can see whether the ledger was actually consulted, distinct from
whether it happened to agree with the single-file figure. A real run
records its own cu_consumed into the ledger after quoting (best-effort;
failure is caught and reported via cu_ledger_write_status, never allowed to
abort the run).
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
    USDG_ADDR,
    USDC_ADDR,
    WETH_ADDR,
    normalize_token_addr,
    execute_precision_quotes,
    scan_episodes,
)
from tools.stock_arb_hourly import (
    get_segment_last_block,
    get_segment_meta,
    is_segment_sealed,
)
from tools.segment_io import (
    iter_segment_files,
    normalized_segment_key,
    open_segment_text,
)
from tools.pool_liquidity_proxy import (
    DEFAULT_STATE_FILE as DEFAULT_LIQUIDITY_STATE_FILE,
    apply_segment_files,
    load_state as load_liquidity_state,
    min_pool_usd_volume_for_episode,
    save_state as save_liquidity_state,
)
from tools import cu_ledger
# R15-TAXCACHE: persistent cross-round/cross-candidate cache for the V2/V3/V4
# transfer-tax probe -- see tools/rh_tax_probe_cache.py's module docstring for the
# ~230 -> ~618.87 CU/candidate regression this closes.
from tools import rh_tax_probe_cache

DEFAULT_CURSOR_FILE = ROOT / "data" / "rh_radar_cursor.json"
DEFAULT_HOURLY_DIR = ROOT / "reports" / "audit8" / "rh_radar" / "hourly"
DEFAULT_RPC_AUDIT_FILE = ROOT / "reports" / "audit8" / "RPC_REQUEST_AUDIT.jsonl"

CURSOR_SCHEMA_VERSION = "ats-rh-radar-cursor/1.0"
# R15-DETAILS: 1.1 -> 1.2 -- episode_detail_record() now persists the
# additional fields listed in its own docstring (block_hash, base/quote
# token addresses, direction, optimal_size_usdg, per-leg raw quote outputs,
# quote block number) needed to independently replay a net-positive episode
# through ExecSimArbV4. Old 1.1 consumers reading only the pre-existing slim
# fields are unaffected (nothing was removed or renamed).
REPORT_SCHEMA_VERSION = "ats-rh-radar-hourly/1.2"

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

# R15-RADARFIX ("insufficient CU reservation" fix): production data showed
# CU_MARGIN_PER_CANDIDATE above (72, derived from the 3-RPC-call model in
# its own comment) is now a STALE floor, not the real per-candidate cost --
# resident hourly reports observed cu_consumed/quoted_count ratios well
# above 72 (e.g. rh_radar_hourly_20260924T200953Z.json: 16112 CU /
# 70 quoted = 230.2 CU/candidate), most recently overshooting cu_limit
# itself (rh_radar_hourly_20260925T025256Z.json: cu_consumed=16244 >
# cu_limit=15000). quote_new_episodes() below no longer gates solely on
# this static constant -- it reserves max(CU_MARGIN_PER_CANDIDATE,
# empirical_mean_cu_per_candidate * DEFAULT_CU_RESERVE_SAFETY_MARGIN),
# where empirical_mean_cu_per_candidate prefers THIS run's own running
# cu_consumed/quoted_count (once at least one candidate has been quoted
# this run) and falls back to the mean of recent real hourly reports'
# cu_consumed/quoted_count for a cold start. CU_MARGIN_PER_CANDIDATE is
# kept as the FLOOR (never reserve less than the documented 3-RPC-call
# minimum), not replaced -- see estimate_cu_reserve_per_candidate().
DEFAULT_CU_RESERVE_SAFETY_MARGIN = 1.15
DEFAULT_CU_RESERVE_LOOKBACK_REPORTS = 5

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

# R15-RADARFIX ("cross-workspace CU ledger" fix): compute_monthly_cu_guard()
# previously read ONLY rpc_audit_file (this workspace's own
# reports/audit8/RPC_REQUEST_AUDIT.jsonl), undercounting true month-to-date
# usage against a physical Alchemy key whenever the SAME key is also used
# from a different checkout/worktree (see tools/cu_ledger.py module
# docstring and tools/cu_ledger_backfill.py for the investigation that
# found this). DEFAULT_CU_LEDGER_KEY_ENV is the environment-variable NAME
# (never the key value) tools.alchemy_audit_client.AlchemyAuditClient
# resolves its key from in this tool's normal (non-BSC) usage -- see that
# module's _load_key(), which tries ATS_ALCHEMY_KEY1 then
# ATS_ALCHEMY_RH_KEY; both aliases resolve to the SAME physical key
# (audit_entry["endpoint_alias"] == "alchemy-rh-key1" regardless of which
# env var supplied it), so "ATS_ALCHEMY_KEY1" is used here as the single
# canonical ledger identifier for that key.
DEFAULT_CU_LEDGER_KEY_ENV = "ATS_ALCHEMY_KEY1"

# R15-TAXCACHE: default path for the persistent transfer-tax-probe cache -- same
# ATS_TAX_PROBE_CACHE_FILE env-var-override / explicit-argument precedent as
# tools/cu_ledger.py's DEFAULT_LEDGER_FILE, re-exported here so this CLI's --help
# shows the real default without importing tools.rh_tax_probe_cache twice.
DEFAULT_TAX_PROBE_CACHE_FILE = rh_tax_probe_cache.DEFAULT_CACHE_FILE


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


def _compute_monthly_cu_guard_from_audit_file(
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


def compute_monthly_cu_guard(
    rpc_audit_path: Path,
    now_utc: datetime,
    guard_pct: float,
    monthly_free_tier_cu: float = MONTHLY_FREE_TIER_CU,
    ledger_file: Optional[Path] = None,
    key_env: Optional[str] = None,
) -> Dict[str, Any]:
    """
    R15-RADARFIX wrapper around _compute_monthly_cu_guard_from_audit_file()
    (the original, unchanged single-audit-file logic -- see its docstring
    for the extrapolation arithmetic, which is identical here).

    Every returned dict now also carries ledger_status / ledger_key_env /
    ledger_month_to_date_cu:
    - ledger_status="NOT_CONFIGURED": ledger_file or key_env was not
      supplied by the caller (the pre-ledger default for anyone calling
      this function directly, e.g. every existing unit test) -- the
      ORIGINAL single-audit-file result is returned unchanged except for
      these three added keys. This is the documented fallback path: "账本
      缺失时回退到原逻辑".
    - ledger_status="MISSING": ledger_file/key_env were supplied but
      tools.cu_ledger.month_to_date() found no ledger file on disk yet
      (e.g. before tools/cu_ledger_backfill.py --apply has ever run) --
      same fallback: the single-audit-file result is used, unchanged.
    - ledger_status="OK": the shared ledger has data for key_env this
      month. month_to_date_cu becomes
      max(ledger_month_to_date_cu, single_audit_file_month_to_date_cu) --
      the max (not the ledger alone) so an incompletely-backfilled ledger
      can never make the guard's month-to-date figure go DOWN relative to
      what the single-file logic already knew; it can only correct the
      single file's undercount upward when the ledger has seen more. All
      other fields (days_elapsed/days_in_month/extrapolated_month_cu/
      threshold_cu/guard_triggered) are recomputed from that combined
      month_to_date_cu, exactly as the single-file path computes them from
      its own month_to_date_cu.
    - ledger_status="ERROR": ledger_file/key_env were supplied but reading
      the ledger raised an exception -- treated exactly like "MISSING"
      (fall back to the single-file result) since an unreadable ledger
      must never be treated as "confirms over budget" any more than an
      unreadable single audit file is (see the original docstring's
      UNKNOWN-is-not-over-budget rule).
    """
    ledger_status = "NOT_CONFIGURED"
    ledger_month_to_date_cu: Optional[float] = None
    ledger_reason: Optional[str] = None

    if ledger_file is not None and key_env is not None:
        try:
            ledger_result = cu_ledger.month_to_date(key_env, now_utc, ledger_file)
            ledger_status = ledger_result["status"]
            if ledger_status == "OK":
                ledger_month_to_date_cu = ledger_result["month_to_date_cu"]
            else:
                ledger_reason = ledger_result.get("reason")
        except Exception as e:
            ledger_status = "ERROR"
            ledger_reason = str(e)

    single_file_guard = _compute_monthly_cu_guard_from_audit_file(
        rpc_audit_path, now_utc, guard_pct, monthly_free_tier_cu
    )

    if ledger_status != "OK" or ledger_month_to_date_cu is None:
        result = dict(single_file_guard)
        result["ledger_status"] = ledger_status
        result["ledger_key_env"] = key_env
        result["ledger_month_to_date_cu"] = ledger_month_to_date_cu
        if ledger_reason is not None:
            result["ledger_reason"] = ledger_reason
        return result

    single_file_mtd = single_file_guard.get("month_to_date_cu") or 0.0
    month_to_date_cu = max(ledger_month_to_date_cu, single_file_mtd)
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
        "lines_parsed": single_file_guard.get("lines_parsed"),
        "ledger_status": "OK",
        "ledger_key_env": key_env,
        "ledger_month_to_date_cu": ledger_month_to_date_cu,
        "single_file_month_to_date_cu": single_file_mtd,
    }


def resolve_base_quote_tokens(
    tokens: Optional[List[str]],
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Given an episode's raw ep["tokens"] pair -- recorded verbatim onto every
    CROSS_POOL episode by radar_full_scanner.py at episode-open time (see
    active_episodes[ep_key]["tokens"] = [pair[0], pair[1]]) and carried through
    into the quoted-episode dict (execute_precision_quotes()'s cand_res =
    dict(cand) copies every candidate field, tokens included) -- returns
    (quote_token, base_token, quote_denomination).

    This re-derives, from data already on the episode, exactly the same
    USDG > USDC > WETH priority radar_full_scanner.py's CROSS_POOL quoting
    branch itself uses to pick tok_quote/tok_base/quote_type before encoding
    the on-chain quote call (see that function, ~line 1904 -- "if USDG_ADDR in
    norm_tokens: tok_quote = USDG_ADDR ... elif USDC_ADDR ... elif WETH_ADDR").
    radar_full_scanner.py exposes no importable helper for this (and may not be
    modified to add one for this task), so this duplicates that one decision
    rather than inventing a different rule -- the same trade-off already made,
    and documented, by load_resolved_pools() above. No RPC call is made here;
    tokens are addresses already sitting on the episode dict.

    Returns (None, None, None) when tokens is missing/short, or when neither
    slot matches USDG/USDC/WETH -- radar_full_scanner.py itself marks that case
    UNPRICED_TOKEN_PAIR and never quotes it, so "no resolvable quote leg" is
    the honest answer, not a guess.
    """
    toks = [normalize_token_addr(t) for t in (tokens or []) if t]
    if len(toks) < 2:
        return None, None, None
    for addr, label in ((USDG_ADDR, "USDG"), (USDC_ADDR, "USDC"), (WETH_ADDR, "WETH")):
        if addr in toks:
            quote_token = addr
            base_token = toks[1] if toks[0] == addr else toks[0]
            return quote_token, base_token, label
    return None, None, None


def episode_detail_record(ep: Dict[str, Any]) -> Dict[str, Any]:
    """
    Audit-oriented per-episode record persisted into every report (see module
    docstring "persisted episode detail"). Includes every field this task's
    original brief named (episode_id/pools/venues/peak_excess/status/gross/
    net/evidence_level) plus is_net_positive.

    R15-DETAILS: appends every additional field an execution-level reviewer
    needs to independently REPLAY a net-positive episode through ExecSimArbV4
    at its original block, direction and size, instead of guessing them (prior
    gap: R15-EXECCHK source B had to try both directions and substitute a
    fixed 25 USDG size because none of this was persisted -- see that script's
    own "KNOWN, HONESTLY-REPORTED DATA LIMITATION" docstring). Every one of
    these was already computed in-memory the moment execute_precision_quotes()
    finished quoting the episode -- reading it here issues zero new RPC calls:
      - block_hash / quote_block_number: the exact blockHash/blockNumber the
        on-chain quote eth_call was pinned to (cand_res["block_hash"],
        cand["open_block"]).
      - base_token / quote_token / quote_denomination: derived via
        resolve_base_quote_tokens() above from ep["tokens"] (see that
        function's docstring for why it is re-derived rather than imported).
      - direction: contracts/ExecSimArbV4.sol's own convention -- 1 = bought
        at pool_a first (A->B), 2 = bought at pool_b first (B->A) -- copied
        straight from cand_res["direction"] (the on-chain quoter's decoded
        RoundtripResult.direction).
      - optimal_size_usdg: the quoted size, in USD-equivalent terms, that
        produced gross_profit_usdg/net_profit_usdg (cand_res["optimal_size_usdg"]).
      - leg1_out_raw / leg2_out_raw: each leg's raw on-chain quote output
        (cand_res["leg1_out_raw"/"leg2_out_raw"], already hex-encoded there).
      - amount_in_raw / eth_price / eth_price_source (review follow-up): the
        EXACT integer amount (in quote_token's native units) actually passed
        into the on-chain quoter, and the eth_price/source used to convert it
        to optimal_size_usdg. amt_in_raw and eth_price were already local
        variables inside execute_precision_quotes() but were never attached
        to cand_res before this follow-up -- unlike every other field listed
        above, reading these required a small, PURELY ADDITIVE change to
        radar_full_scanner.py (four `cand_res["..."] = <already-computed
        local>` assignments; no control flow, RPC call, or computed value was
        changed). This is a deliberate, reviewer-directed exception to this
        module's original "radar_full_scanner.py is never modified" design
        note further up this file -- flagged here explicitly rather than
        silently narrowing that note's scope. Without amount_in_raw, a
        WETH-denominated episode's original raw size could not be recovered
        at all (optimal_size_usdg alone is a lossy, price-dependent
        conversion); see build_execsim_arb_v4_params() below for how it is
        used.

    An episode that was never actually quoted (candidate-only / liquidity-
    filtered / implausible-excess / CU-skipped) genuinely has none of these
    values yet -- they are recorded as None, the same "missing != fabricated"
    rule the pre-existing slim fields already followed, never a placeholder.
    """
    quote_token, base_token, quote_denomination = resolve_base_quote_tokens(ep.get("tokens"))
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
        # -- R15-DETAILS additions (see docstring above) --
        "block_hash": ep.get("block_hash"),
        "quote_block_number": ep.get("open_block"),
        "base_token": base_token,
        "quote_token": quote_token,
        "quote_denomination": quote_denomination,
        "direction": ep.get("direction"),
        "optimal_size_usdg": ep.get("optimal_size_usdg"),
        "leg1_out_raw": ep.get("leg1_out_raw"),
        "leg2_out_raw": ep.get("leg2_out_raw"),
        # -- R15-DETAILS review follow-up: the exact raw quote-token amount
        # (in tok_quote's native units, NOT the lossy USD-converted
        # optimal_size_usdg) that was actually passed to the on-chain quoter,
        # plus the eth_price radar_full_scanner.py computed at this episode's
        # block_hash and where that price came from (real WETH/USDG slot0 vs
        # the 2750.0 fallback constant). Both now persisted verbatim from
        # radar_full_scanner.py's own in-memory values at quote time (see
        # execute_precision_quotes(): cand_res["amount_in_raw"]/["eth_price"]/
        # ["eth_price_source"]) -- zero new RPC calls. Reports written before
        # this change genuinely do not have these keys on ep, so they still
        # come back as None here, same "missing != fabricated" rule.
        "amount_in_raw": ep.get("amount_in_raw"),
        "eth_price": ep.get("eth_price"),
        "eth_price_source": ep.get("eth_price_source"),
    }


# Native on-chain decimals for the quote-leg tokens radar_full_scanner.py's
# CROSS_POOL quoting branch supports -- mirrors the literal 10**6 / 10**18
# conversions it uses when building amounts_in / optimal_size_usdg (see
# resolve_base_quote_tokens()'s docstring for the exact source line range).
_QUOTE_TOKEN_NATIVE_DECIMALS = {"USDG": 6, "USDC": 6, "WETH": 18}


def build_execsim_arb_v4_params(detail: Dict[str, Any]) -> Dict[str, Any]:
    """
    Pure function -- no I/O, no RPC, no filesystem access. Given one
    episode_detail_record()-shaped dict, returns the argument set an
    execution-level replay script would hand to ExecSimArbV4.executeArbMixed
    (contracts/ExecSimArbV4.sol: legA/legB built from pool_a/pool_b, tokenQuote,
    tokenBase, direction, amountIn) to reproduce THIS episode's quote at its
    ORIGINAL block, direction and size -- never a fixed stand-in size or a
    both-directions guess.

    Returns {"reconstructable": False, "reason": "<why>", ...} -- never a
    silently-approximate value -- when:
      - the episode's status != "QUOTED" (it was never actually sent to the
        on-chain quoter, so none of these values exist yet); or
      - any of block_hash / quote_block_number / direction / base_token /
        quote_token / quote_denomination is missing on a QUOTED episode
        (should not happen, but is checked rather than assumed); or
      - neither amount_in_raw nor a reconstructable optimal_size_usdg is
        available (see the two size sources below).

    Size source, in priority order:
      1. detail["amount_in_raw"] -- the EXACT integer amount (in
         quote_token's native units) radar_full_scanner.py's
         execute_precision_quotes() actually passed into the on-chain quoter
         for this episode (cand_res["amount_in_raw"] = amt_in_raw, persisted
         verbatim, zero conversion). Used whenever present, for ANY
         quote_denomination including WETH -- this is what closes the
         WETH-episode gap: the value was in memory at quote time all along,
         it just was not being read out of the episode dict before.
      2. Fallback, only when amount_in_raw is missing (e.g. an hourly report
         written before this field existed) AND quote_denomination is USDG or
         USDC: radar_full_scanner.py's own amounts_in were exact multiples of
         10**6 (AMOUNT_GRID_USDG entries times 10**6) and
         optimal_size_usdg = amt_in_raw // 10**6 with no rounding loss for
         these two denominations (both integer-USD-pegged at 6 decimals) --
         so amount_in_raw = optimal_size_usdg * 10**6 recovers the exact
         original raw amount, not an approximation. For quote_denomination
         WETH with no amount_in_raw, optimal_size_usdg was produced via a
         lossy, price-dependent round((amt_in_raw/1e18)*eth_price, 2) and
         cannot be inverted exactly -- reconstructable=False with that reason
         stated, never a fabricated value.
    """
    status = detail.get("status")
    if status != "QUOTED":
        return {
            "reconstructable": False,
            "reason": (
                f"episode status is {status!r}, not 'QUOTED' -- it was never "
                "actually sent to the on-chain quoter, so no block/direction/"
                "size exists to replay"
            ),
            "pool_a": detail.get("pool_a"),
            "pool_b": detail.get("pool_b"),
            "amount_in_raw": None,
        }

    required_fields = (
        "block_hash",
        "quote_block_number",
        "direction",
        "base_token",
        "quote_token",
        "quote_denomination",
    )
    missing = sorted(f for f in required_fields if detail.get(f) is None)
    if missing:
        return {
            "reconstructable": False,
            "reason": f"episode status is 'QUOTED' but missing required field(s): {missing}",
            "pool_a": detail.get("pool_a"),
            "pool_b": detail.get("pool_b"),
            "amount_in_raw": None,
        }

    quote_denomination = detail["quote_denomination"]

    def _ok(amount_in_raw: int, amount_in_source: str) -> Dict[str, Any]:
        return {
            "reconstructable": True,
            "reason": None,
            "pool_a": detail.get("pool_a"),
            "pool_b": detail.get("pool_b"),
            "token_quote": detail["quote_token"],
            "token_base": detail["base_token"],
            "direction": detail["direction"],
            "block_number": detail["quote_block_number"],
            "block_hash": detail["block_hash"],
            "amount_in_raw": amount_in_raw,
            "amount_in_source": amount_in_source,
        }

    if detail.get("amount_in_raw") is not None:
        return _ok(
            int(detail["amount_in_raw"]),
            "exact: detail['amount_in_raw'] persisted verbatim from "
            "radar_full_scanner.py's cand_res['amount_in_raw'] at quote time "
            f"(quote_denomination={quote_denomination}, no conversion applied)",
        )

    # No amount_in_raw on this record -- either an old report written before
    # this field existed, or a corrupted record. USDG/USDC can still be
    # exactly reconstructed from optimal_size_usdg; WETH cannot.
    if detail.get("optimal_size_usdg") is None:
        return {
            "reconstructable": False,
            "reason": (
                "neither amount_in_raw nor optimal_size_usdg is present on this "
                "QUOTED episode -- no size to replay with"
            ),
            "pool_a": detail.get("pool_a"),
            "pool_b": detail.get("pool_b"),
            "amount_in_raw": None,
        }

    decimals = _QUOTE_TOKEN_NATIVE_DECIMALS.get(quote_denomination)
    if quote_denomination in ("USDG", "USDC"):
        amount_in_raw = int(round(detail["optimal_size_usdg"] * (10 ** decimals)))
        return _ok(
            amount_in_raw,
            f"exact fallback (amount_in_raw missing on this record): optimal_size_usdg * 10**{decimals} "
            f"({quote_denomination} is integer-USD-pegged at this decimals count in "
            "radar_full_scanner.py's own conversion; no eth_price rounding was "
            "involved for this denomination)",
        )

    if quote_denomination == "WETH":
        reason = (
            "amount_in_raw is missing on this record (report predates that field) "
            "and quote_denomination is WETH: optimal_size_usdg was derived from "
            "amt_in_raw via a price-dependent round((amt_in_raw/1e18)*eth_price, 2) "
            "in radar_full_scanner.py's quoting branch, which cannot be inverted "
            "exactly -- amount_in_raw cannot be recovered without a new RPC call, "
            "which this task forbids"
        )
    else:
        reason = f"unrecognized quote_denomination {quote_denomination!r}"

    return {
        "reconstructable": False,
        "reason": reason,
        "pool_a": detail.get("pool_a"),
        "pool_b": detail.get("pool_b"),
        "token_quote": detail.get("quote_token"),
        "token_base": detail.get("base_token"),
        "direction": detail.get("direction"),
        "block_number": detail.get("quote_block_number"),
        "block_hash": detail.get("block_hash"),
        "amount_in_raw": None,
        "amount_in_source": None,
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
                    if "processed_segments" in data and isinstance(data["processed_segments"], dict):
                        data["processed_segments"] = {
                            normalized_segment_key(k): v
                            for k, v in data["processed_segments"].items()
                        }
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
    Returns [(seg_path, run_dir), ...] for every segment file (.jsonl and .jsonl.gz) under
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
        for seg in iter_segment_files(run_dir):
            pairs.append((seg, run_dir))
    for seg in iter_segment_files(raw_dir):
        pairs.append((seg, raw_dir))
    return pairs


def find_newly_sealed_segments(
    raw_dir: Path,
    processed_set: Dict[str, Any] | Set[str],
) -> List[Tuple[str, Path, int, Dict[str, Any]]]:
    """
    Returns [(rel_path, seg_path, last_block, meta), ...] for every segment
    file under raw_dir that is (a) not already present in processed_set and
    (b) sealed per tools.stock_arb_hourly.is_segment_sealed() -- imported
    verbatim, not reimplemented, per this task's brief.
    Normalizes cursor rel_path keys by stripping .gz suffix.
    """
    if isinstance(processed_set, dict) and "processed_segments" in processed_set and isinstance(processed_set["processed_segments"], dict):
        processed_set = processed_set["processed_segments"]

    results: List[Tuple[str, Path, int, Dict[str, Any]]] = []
    manifest_cache: Dict[Path, Dict[str, Any]] = {}

    for seg_path, run_dir in enumerate_all_segment_files(raw_dir):
        rel_path = normalized_segment_key(str(seg_path.relative_to(raw_dir)))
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
                            manifest_map[normalized_segment_key(fn)] = item
                except Exception:
                    pass
            manifest_cache[run_dir] = manifest_map

        last_block = get_segment_last_block(seg_path)
        meta = get_segment_meta(seg_path, manifest_cache[run_dir].get(normalized_segment_key(seg_path.name)))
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
            # Preserve .gz in stage directory symlink name so decompression works
            stage_rel = rel_path + ".gz" if str(seg_path).endswith(".gz") and not rel_path.endswith(".gz") else rel_path
            target = stage_dir / stage_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(seg_path.resolve())

        completed_episodes, raw_ticks, stale_ticks, duration_dist, pair_counts = scan_episodes(
            raw_dir=stage_dir,
            registry_file=registry_file,
            max_freshness_blocks=max_freshness_blocks,
        )

    return completed_episodes, raw_ticks, stale_ticks, duration_dist, dict(pair_counts)


def load_recent_cu_per_candidate_samples(
    hourly_dir: Path,
    lookback_n: int,
    exclude_report_path: Optional[Path] = None,
) -> List[float]:
    """
    Reads up to lookback_n most-recent REAL (dry_run=False) hourly reports
    under hourly_dir (rh_radar_hourly_*.json, newest-filename-first -- the
    timestamp embedded in the filename is sortable), and returns one
    observed (cu_consumed / quoted_count) ratio per report that has
    quoted_count > 0. This is the "recent hourly reports" empirical source
    estimate_cu_reserve_per_candidate() falls back to for a cold-start run
    (one with no in-run quoted candidates yet).

    A report that cannot be read/parsed, has dry_run=True, or has
    quoted_count in (0, None) is simply skipped -- never fabricated as a 0
    or a copy of some other report's ratio. exclude_report_path lets a
    caller avoid reading a report path it knows is not yet a completed,
    on-disk report (defensive; this function is always called BEFORE this
    run's own report is written, so in practice there is nothing to
    exclude, but the parameter keeps the function safe to reuse from
    contexts, e.g. tests, that share a hourly_dir with an in-progress
    write).
    """
    if lookback_n <= 0 or not hourly_dir.is_dir():
        return []

    paths = sorted(hourly_dir.glob("rh_radar_hourly_*.json"), reverse=True)
    samples: List[float] = []
    for p in paths:
        if len(samples) >= lookback_n:
            break
        if exclude_report_path is not None:
            try:
                if p.resolve() == Path(exclude_report_path).resolve():
                    continue
            except OSError:
                pass
        try:
            with open(p, "r", encoding="utf-8") as f:
                rec = json.load(f)
        except Exception:
            continue
        if rec.get("dry_run"):
            continue
        quoted_count = rec.get("quoted_count")
        cu_consumed = rec.get("cu_consumed")
        if not quoted_count or cu_consumed is None:
            continue
        try:
            samples.append(float(cu_consumed) / float(quoted_count))
        except (TypeError, ZeroDivisionError):
            continue
    return samples


def estimate_cu_reserve_per_candidate(
    historical_samples: List[float],
    current_run_consumed: float,
    current_run_quoted_count: int,
    floor: float = CU_MARGIN_PER_CANDIDATE,
    safety_margin: float = DEFAULT_CU_RESERVE_SAFETY_MARGIN,
) -> Tuple[float, Dict[str, Any]]:
    """
    Returns (reserve_cu, detail): the CU quote_new_episodes() should reserve
    for the NEXT candidate before calling execute_precision_quotes() again.

    reserve_cu = max(floor, empirical_mean_cu_per_candidate * safety_margin)

    empirical_mean_cu_per_candidate source, in priority order (never
    blended/averaged across sources -- always exactly one, recorded in
    detail["source"] so the choice is auditable):
    1. "in_run_running_average": current_run_consumed /
       current_run_quoted_count, once at least one candidate has actually
       been quoted THIS run -- the most current, run-specific signal
       (adapts immediately if e.g. R15-TAXV34's transfer-tax probing makes
       this run's real per-candidate cost differ from history).
    2. "historical_report_average": mean(historical_samples) -- recent real
       hourly reports' own cu_consumed/quoted_count ratios -- used ONLY
       before this run has quoted anything (current_run_quoted_count == 0),
       i.e. the cold-start case where there is no in-run signal yet.
    3. "floor_only": neither source has data (first candidate of a run with
       an empty/unreadable hourly_dir) -- reserve_cu == floor exactly,
       empirical_mean_cu_per_candidate is reported as 0.0 (not fabricated
       as floor itself, so the report is honest about "no empirical signal
       was available" rather than implying one was observed).
    """
    if current_run_quoted_count > 0:
        empirical_mean = current_run_consumed / current_run_quoted_count
        source = "in_run_running_average"
        sample_n = current_run_quoted_count
    elif historical_samples:
        empirical_mean = sum(historical_samples) / len(historical_samples)
        source = "historical_report_average"
        sample_n = len(historical_samples)
    else:
        empirical_mean = 0.0
        source = "floor_only"
        sample_n = 0

    reserve_cu = max(float(floor), empirical_mean * safety_margin)
    detail = {
        "source": source,
        "sample_n": sample_n,
        "empirical_mean_cu_per_candidate": round(empirical_mean, 4),
        "safety_margin": safety_margin,
        "floor": floor,
        "reserve_cu": round(reserve_cu, 4),
    }
    return reserve_cu, detail


def quote_new_episodes(
    sorted_episodes: List[Dict[str, Any]],
    client: Any,
    resolved_pools: Dict[str, Any],
    cu_limit: int,
    quoter_sol_file: Path = QUOTER_SOL_FILE,
    historical_cu_per_candidate_samples: Optional[List[float]] = None,
    cu_reserve_floor: float = CU_MARGIN_PER_CANDIDATE,
    cu_reserve_safety_margin: float = DEFAULT_CU_RESERVE_SAFETY_MARGIN,
    tax_probe_cache: Optional[Dict[str, Any]] = None,
    tax_result_ttl_seconds: float = rh_tax_probe_cache.DEFAULT_TAX_RESULT_TTL_SECONDS,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any], Dict[str, Any]]:
    """
    Quotes sorted_episodes (expected pre-sorted descending by
    peak_excess_bps) strictly in the given order, one candidate at a time
    via execute_precision_quotes(client, [episode], resolved_pools, ...),
    stopping BEFORE any candidate whose call could push
    client.lane_cu_consumed past cu_limit.

    R15-RADARFIX: the stop check no longer gates on the static
    CU_MARGIN_PER_CANDIDATE constant alone (production data showed it
    underestimates real per-candidate cost -- see the constant's own
    comment). Before EACH candidate, the reserve is recomputed via
    estimate_cu_reserve_per_candidate() from this run's own running
    cu_consumed/quoted-so-far (once available) or a recent-hourly-reports
    historical average (cold start), floored at cu_reserve_floor and
    inflated by cu_reserve_safety_margin. The stop condition is: if
    client.lane_cu_consumed + reserve_cu > cu_limit, do not call
    execute_precision_quotes() again.

    execute_precision_quotes() itself has no cu_limit parameter: R13-H3's
    Neyman sampler is what bounds its RPC volume upstream in
    radar_full_scanner.run_full_radar(), and this hourly incremental runner
    does no such sampling (every new episode is a genuine candidate). Since
    radar_full_scanner.py may not be modified to add a cu_limit parameter or
    an early-stop hook, calling it once per episode -- checking the budget
    between calls -- is how this tool achieves the same CU governance
    stock_arb_hourly.quote_candidate_episodes() gets from a single loop with
    an inline budget check.

    Returns (quoted, unquoted, cu_reserve_estimate) where quoted is the
    concatenation of every execute_precision_quotes() result (regardless of
    on-chain outcome -- QUOTED / QUOTER_REVERT / V4_QUOTE_UNSUPPORTED / etc.
    are all "quoted" in the sense that an on-chain query was attempted),
    unquoted is the tail of sorted_episodes that never got a call because
    the CU budget was (or would have been) exhausted first, and
    cu_reserve_estimate is the LAST reserve-detail dict computed (i.e. the
    one that governed the stop/continue decision for the final candidate
    examined) -- persisted into the report for audit visibility into which
    source/value gated this run's truncation.
    """
    quoted: List[Dict[str, Any]] = []
    unquoted: List[Dict[str, Any]] = []
    budget_exhausted = False
    historical_samples = historical_cu_per_candidate_samples or []
    last_reserve_detail: Dict[str, Any] = {
        "source": "floor_only",
        "sample_n": 0,
        "empirical_mean_cu_per_candidate": 0.0,
        "safety_margin": cu_reserve_safety_margin,
        "floor": cu_reserve_floor,
        "reserve_cu": round(float(cu_reserve_floor), 4),
    }

    # R15-TAXCACHE: this loop calls execute_precision_quotes() once PER CANDIDATE (see
    # this function's own docstring above), so the tax_probe_cache dict -- passed by
    # reference, mutated in place by each call's internal probe_transfer_tax_cached() --
    # is what lets slot/tax-result hits carry over from one candidate to the next WITHIN
    # this run, on top of carrying over ACROSS hourly runs via the caller's load/save of
    # the same on-disk file. Each call's own tax_probe_cache_stats sub-dict is summed
    # here into cache_stats_totals rather than kept per-candidate, since the report only
    # needs this run's aggregate hit rate / CU-saved estimate, not a per-episode
    # breakdown.
    cache_stats_totals: Dict[str, Any] = {
        "tax_result_cache_hits": 0,
        "tax_result_cache_misses": 0,
        "slot_cache_hits": 0,
        "slot_cache_misses": 0,
        "slot_cache_invalidations": 0,
        "cu_saved_estimate_cu": 0.0,
        "cu_saved_estimate_measured_calls": 0,
    }

    for ep in sorted_episodes:
        reserve_cu, reserve_detail = estimate_cu_reserve_per_candidate(
            historical_samples,
            client.lane_cu_consumed,
            len(quoted),
            floor=cu_reserve_floor,
            safety_margin=cu_reserve_safety_margin,
        )
        last_reserve_detail = reserve_detail

        if budget_exhausted or (client.lane_cu_consumed + reserve_cu > cu_limit):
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
            tax_probe_cache=tax_probe_cache,
            tax_result_ttl_seconds=tax_result_ttl_seconds,
        )
        quoted.extend(results)

        cand_cache_stats = _stats.get("tax_probe_cache_stats") or {}
        cache_stats_totals["tax_result_cache_hits"] += cand_cache_stats.get("tax_result_cache_hits", 0)
        cache_stats_totals["tax_result_cache_misses"] += cand_cache_stats.get("tax_result_cache_misses", 0)
        cache_stats_totals["slot_cache_hits"] += cand_cache_stats.get("slot_cache_hits", 0)
        cache_stats_totals["slot_cache_misses"] += cand_cache_stats.get("slot_cache_misses", 0)
        cache_stats_totals["slot_cache_invalidations"] += cand_cache_stats.get("slot_cache_invalidations", 0)
        if cand_cache_stats.get("cu_saved_estimate_cu") is not None:
            cache_stats_totals["cu_saved_estimate_cu"] += cand_cache_stats["cu_saved_estimate_cu"]
            cache_stats_totals["cu_saved_estimate_measured_calls"] += 1

    tax_lookups = cache_stats_totals["tax_result_cache_hits"] + cache_stats_totals["tax_result_cache_misses"]
    if tax_lookups == 0:
        cache_stats_totals["cache_hit_rate"] = None
        cache_stats_totals["cache_hit_rate_status"] = "DEGENERATE: tax_result_cache_hits + tax_result_cache_misses == 0 this run (no V2/V3/V4 leg reached the tax probe)"
    else:
        cache_stats_totals["cache_hit_rate"] = round(cache_stats_totals["tax_result_cache_hits"] / tax_lookups, 4)
        cache_stats_totals["cache_hit_rate_status"] = "OK"
    if cache_stats_totals["cu_saved_estimate_measured_calls"] == 0:
        cache_stats_totals["cu_saved_estimate_cu"] = None
        cache_stats_totals["cu_saved_estimate_status"] = "UNMEASURED: no candidate this run produced a measured cu_saved_estimate_cu"
    else:
        cache_stats_totals["cu_saved_estimate_cu"] = round(cache_stats_totals["cu_saved_estimate_cu"], 2)
        cache_stats_totals["cu_saved_estimate_status"] = "OK"
    cache_stats_totals["tax_probe_cache_enabled"] = tax_probe_cache is not None

    return quoted, unquoted, last_reserve_detail, cache_stats_totals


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
    cu_reserve_estimate: Dict[str, Any],
) -> Dict[str, Any]:
    """Zero-RPC preview report. Never calls execute_precision_quotes() or any
    client method; the "would-quote" split below is an ESTIMATE derived from
    cu_reserve_estimate["reserve_cu"] (R15-RADARFIX: a caller-computed,
    empirical-history-based reserve -- see estimate_cu_reserve_per_candidate;
    dry-run always uses its "historical_report_average"/"floor_only" source
    since it never quotes, so there is no in-run signal), not an observed
    cost. sorted_episodes here is already the max-excess-bps-filtered,
    min-pool-usd-volume-filtered, descending-peak_excess_bps ranking (see
    run_incremental_hourly_rh_radar); implausible_episodes and
    liquidity_filtered_episodes are the two excluded tails, reported
    separately, never merged into would_skip."""
    cu_reserve_cu = cu_reserve_estimate["reserve_cu"]
    max_candidates_est = int(cu_limit // cu_reserve_cu) if cu_reserve_cu > 0 else 0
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
        f"{max_candidates_est} fit within cu_limit={cu_limit} (estimated {cu_reserve_cu:.2f} CU/candidate, "
        f"source={cu_reserve_estimate['source']}, sample_n={cu_reserve_estimate['sample_n']}): "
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
        "cu_reserve_estimate": cu_reserve_estimate,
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
    cu_reserve_estimate: Dict[str, Any],
) -> Dict[str, Any]:
    """unquoted here is strictly the CU-truncated tail of the ranked
    (<=max_excess_bps AND >=min_pool_usd_volume) queue -- implausible_episodes
    and liquidity_filtered_episodes (each excluded from ranking entirely, for
    a different reason) are reported separately and must never be folded
    into unquoted. cu_reserve_estimate is the last per-candidate reserve
    detail quote_new_episodes() computed (R15-RADARFIX) -- persisted for
    audit visibility into what source/value gated this run's truncation."""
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
        + f"). Quoted {len(quoted)} candidate(s) consuming {cu_consumed} of {cu_limit} CU budget "
        f"(last CU reserve/candidate={cu_reserve_estimate['reserve_cu']:.2f}, "
        f"source={cu_reserve_estimate['source']}, sample_n={cu_reserve_estimate['sample_n']}); "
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
        "cu_reserve_estimate": cu_reserve_estimate,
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
    cu_reserve_lookback_n: int = DEFAULT_CU_RESERVE_LOOKBACK_REPORTS,
    cu_reserve_safety_margin: float = DEFAULT_CU_RESERVE_SAFETY_MARGIN,
    cu_reserve_lookback_dir: Optional[Path] = None,
    cu_ledger_file: Optional[Path] = None,
    cu_ledger_key_env: str = DEFAULT_CU_LEDGER_KEY_ENV,
    # R15-TAXCACHE: mirrors cu_ledger_file's own precedent immediately above --
    # function-level default is None (disabled/isolated, so a direct call from a test or
    # another workspace never touches the real default cache file by accident); the real
    # production default (DEFAULT_TAX_PROBE_CACHE_FILE) is applied only at the CLI layer
    # (main()'s --tax-probe-cache-file argparse default), exactly like --cu-ledger-file.
    tax_probe_cache_file: Optional[Path] = None,
    tax_result_ttl_seconds: float = rh_tax_probe_cache.DEFAULT_TAX_RESULT_TTL_SECONDS,
) -> Dict[str, Any]:
    """guard_now_utc: injectable "current time" for the monthly CU guard's
    month-to-date/extrapolation computation ONLY (defaults to real
    datetime.now(timezone.utc) when None). Does not affect the report's own
    timestamp_utc field or any cursor/state timestamps -- exists solely so
    tests can exercise the guard's month-boundary/extrapolation arithmetic
    deterministically, independent of the real wall-clock date.

    cu_reserve_lookback_n / cu_reserve_safety_margin / cu_reserve_lookback_dir
    (R15-RADARFIX): govern the empirical per-candidate CU reserve estimate
    (see estimate_cu_reserve_per_candidate) used both to gate real quoting
    (quote_new_episodes) and to preview dry-run's would-quote count.
    cu_reserve_lookback_dir defaults to out_dir (this tool's own hourly
    report directory -- the natural, always-available history source);
    overridable so a test/caller can point it at a different directory of
    recorded hourly reports without changing where THIS run's own report is
    written.

    cu_ledger_file / cu_ledger_key_env (R15-RADARFIX): when cu_ledger_file
    is not None, compute_monthly_cu_guard() additionally consults the
    shared cross-workspace ledger (tools/cu_ledger.py) for cu_ledger_key_env
    (default "ATS_ALCHEMY_KEY1"), and a real (non-dry-run) run records its
    own cu_consumed into that ledger after quoting. Defaults to None
    (disabled) here so every existing direct caller -- unit tests included
    -- keeps the pre-ledger, single-audit-file-only behavior deterministic
    regardless of what a REAL shared ledger file on this machine currently
    contains; main()/the CLI supplies the real default ledger path (see
    tools.cu_ledger.DEFAULT_LEDGER_FILE) so production runs opt in
    automatically without any test depending on that real path's state."""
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
    cu_guard = compute_monthly_cu_guard(
        rpc_audit_file,
        effective_now_utc,
        monthly_cu_guard_pct,
        ledger_file=cu_ledger_file,
        key_env=cu_ledger_key_env,
    )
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

    # R15-RADARFIX: historical per-candidate CU samples (recent real hourly
    # reports' own cu_consumed/quoted_count ratios), read once here from
    # cu_reserve_lookback_dir (defaults to out_dir). Used as the cold-start
    # fallback source for BOTH the dry-run preview's estimate below and the
    # real quote_new_episodes() loop's per-candidate reserve (see
    # estimate_cu_reserve_per_candidate).
    lookback_dir = cu_reserve_lookback_dir if cu_reserve_lookback_dir is not None else out_dir
    historical_cu_samples = load_recent_cu_per_candidate_samples(lookback_dir, cu_reserve_lookback_n)

    # naive_diagnostic's naive_top_n uses the SAME candidate-count estimate
    # the dry-run preview reports (cold-start: no in-run quoting has
    # happened yet at this point in either branch), so the two stay
    # consistent with each other.
    preview_reserve_cu, preview_reserve_detail = estimate_cu_reserve_per_candidate(
        historical_cu_samples,
        current_run_consumed=0,
        current_run_quoted_count=0,
        floor=CU_MARGIN_PER_CANDIDATE,
        safety_margin=cu_reserve_safety_margin,
    )
    max_candidates_est = int(effective_cu_limit // preview_reserve_cu) if preview_reserve_cu > 0 else 0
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
            cu_reserve_estimate=preview_reserve_detail,
        )
    else:
        active_client = client if client is not None else AlchemyAuditClient()

        # R15-TAXCACHE: load the persistent transfer-tax-probe cache once before this
        # run's candidate loop (tax_probe_cache_file may be None -- explicitly disabled
        # by a caller -- in which case tax_probe_cache_obj stays None and
        # quote_new_episodes()/execute_precision_quotes() fall back to the pre-
        # R15-TAXCACHE fresh-every-candidate behavior). load_cache() never raises (a
        # missing/corrupt file yields an empty working cache), so this can never abort
        # an otherwise-successful run.
        tax_probe_cache_obj = None
        if tax_probe_cache_file is not None:
            tax_probe_cache_obj = rh_tax_probe_cache.load_cache(Path(tax_probe_cache_file))

        quoted, unquoted, cu_reserve_estimate, tax_probe_cache_run_stats = quote_new_episodes(
            sorted_episodes=sorted_episodes,
            client=active_client,
            resolved_pools=resolved_pools,
            cu_limit=effective_cu_limit,
            historical_cu_per_candidate_samples=historical_cu_samples,
            cu_reserve_floor=CU_MARGIN_PER_CANDIDATE,
            cu_reserve_safety_margin=cu_reserve_safety_margin,
            tax_probe_cache=tax_probe_cache_obj,
            tax_result_ttl_seconds=tax_result_ttl_seconds,
        )

        tax_probe_cache_write_status = "SKIPPED_NOT_CONFIGURED"
        if tax_probe_cache_file is not None:
            try:
                rh_tax_probe_cache.save_cache_atomic(tax_probe_cache_obj, Path(tax_probe_cache_file))
                tax_probe_cache_write_status = "OK"
            except Exception as e:
                tax_probe_cache_write_status = f"ERROR: {e}"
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
            cu_reserve_estimate=cu_reserve_estimate,
        )

        # R15-RADARFIX: keep the shared cross-workspace CU ledger current so
        # FUTURE runs' compute_monthly_cu_guard() (here or from any other
        # workspace importing tools/cu_ledger.py) see this run's real
        # consumption. Best-effort: a ledger write failure must never abort
        # or corrupt this run's own report/cursor -- it is caught and
        # recorded in the report's own cu_ledger_write_status field, never
        # silently swallowed.
        if cu_ledger_file is not None:
            try:
                cu_ledger.record(
                    cu_ledger_key_env,
                    report["cu_consumed"],
                    source=str(report_path),
                    ts=effective_now_utc,
                    ledger_file=cu_ledger_file,
                )
                report["cu_ledger_write_status"] = "OK"
            except Exception as e:
                report["cu_ledger_write_status"] = f"ERROR: {e}"
        else:
            report["cu_ledger_write_status"] = "SKIPPED_NOT_CONFIGURED"

        # R15-TAXCACHE: cache hit rate / CU-saved estimate for this run (see
        # quote_new_episodes()'s own docstring for how cache_hit_rate_status/
        # cu_saved_estimate_status get set to a DEGENERATE/UNMEASURED reason instead of a
        # fabricated number when the relevant denominator is 0), plus the persistent
        # cache's own write status -- same best-effort, never-abort-the-run discipline as
        # cu_ledger_write_status above.
        report["tax_probe_cache"] = dict(tax_probe_cache_run_stats)
        report["tax_probe_cache"]["cache_file"] = str(tax_probe_cache_file) if tax_probe_cache_file is not None else None
        report["tax_probe_cache"]["write_status"] = tax_probe_cache_write_status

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
    parser.add_argument(
        "--cu-reserve-lookback-n",
        type=int,
        default=DEFAULT_CU_RESERVE_LOOKBACK_REPORTS,
        help=(
            "R15-RADARFIX: number of recent real hourly reports (from --out-dir) whose "
            "cu_consumed/quoted_count ratio feeds the cold-start (no in-run quoting yet) "
            "empirical per-candidate CU reserve estimate. "
            f"Default {DEFAULT_CU_RESERVE_LOOKBACK_REPORTS}."
        ),
    )
    parser.add_argument(
        "--cu-reserve-safety-margin",
        type=float,
        default=DEFAULT_CU_RESERVE_SAFETY_MARGIN,
        help=(
            "R15-RADARFIX: per-candidate CU reserve = max(CU_MARGIN_PER_CANDIDATE floor, "
            "empirical_mean_cu_per_candidate * this margin). "
            f"Default {DEFAULT_CU_RESERVE_SAFETY_MARGIN}."
        ),
    )
    parser.add_argument(
        "--cu-ledger-file",
        type=str,
        default=str(cu_ledger.DEFAULT_LEDGER_FILE),
        help=(
            "R15-RADARFIX: path to the shared cross-workspace CU ledger (tools/cu_ledger.py). "
            "The monthly CU guard additionally consults this ledger for --cu-ledger-key-env "
            "(taking max(ledger, this workspace's own --rpc-audit-file) so an incomplete "
            "ledger can never under-report relative to the pre-ledger single-file logic), and "
            "a real (non-dry-run) run records its own cu_consumed into it after quoting. Pass "
            'an empty string ("") to disable the ledger entirely and fall back to the original '
            f"single-audit-file-only guard. Default {cu_ledger.DEFAULT_LEDGER_FILE}."
        ),
    )
    parser.add_argument(
        "--cu-ledger-key-env",
        type=str,
        default=DEFAULT_CU_LEDGER_KEY_ENV,
        help=(
            "R15-RADARFIX: the API key's environment-variable NAME (never the key value) "
            "this run's CU consumption is attributed to in the shared ledger. "
            f"Default {DEFAULT_CU_LEDGER_KEY_ENV}."
        ),
    )
    parser.add_argument(
        "--tax-probe-cache-file",
        type=str,
        default=str(DEFAULT_TAX_PROBE_CACHE_FILE),
        help=(
            "R15-TAXCACHE: path to the persistent, cross-round transfer-tax-probe cache "
            "(tools/rh_tax_probe_cache.py) -- closes the ~230 -> ~618.87 CU/candidate "
            "regression R15-TAXV34 (PR #39) introduced by letting a token's known balance "
            "storage slot and (token, recipient) tax verdict survive across candidates in "
            "this run AND across hourly runs, instead of being re-probed from scratch every "
            "time. Pass an empty string (\"\") to disable it entirely and fall back to the "
            f"pre-R15-TAXCACHE fresh-every-run behavior. Default {DEFAULT_TAX_PROBE_CACHE_FILE}."
        ),
    )
    parser.add_argument(
        "--tax-result-ttl-seconds",
        type=float,
        default=rh_tax_probe_cache.DEFAULT_TAX_RESULT_TTL_SECONDS,
        help=(
            "R15-TAXCACHE: max age (seconds) a cached (token, recipient) tax verdict is "
            "trusted before being treated as a miss and re-probed fresh. The balance-"
            "storage-slot half of the cache has no TTL (see tools/rh_tax_probe_cache.py's "
            f"module docstring for why). Default {rh_tax_probe_cache.DEFAULT_TAX_RESULT_TTL_SECONDS} "
            "(24 hours)."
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
        min_pool_usd_volume=args.min_pool_usd_volume,
        liquidity_state_file=Path(args.liquidity_state),
        monthly_cu_guard_pct=args.monthly_cu_guard_pct,
        rpc_audit_file=Path(args.rpc_audit_file),
        cu_reserve_lookback_n=args.cu_reserve_lookback_n,
        cu_reserve_safety_margin=args.cu_reserve_safety_margin,
        cu_ledger_file=Path(args.cu_ledger_file) if args.cu_ledger_file else None,
        cu_ledger_key_env=args.cu_ledger_key_env,
        tax_probe_cache_file=Path(args.tax_probe_cache_file) if args.tax_probe_cache_file else None,
        tax_result_ttl_seconds=args.tax_result_ttl_seconds,
    )


if __name__ == "__main__":
    main()
