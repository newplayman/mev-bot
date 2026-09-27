#!/usr/bin/env python3
"""
BSC Forward Capture -- External Read-Only Watchdog (R14-BSCINT).

Reads the capture's own status heartbeat file (default
reports/BSC_FORWARD_CAPTURE_STATUS.json) and judges liveness from its
watchdog block, WITHOUT touching the capture process in any way: this
script never sends a signal, never kills anything, and never writes to the
capture's own files. It only reads and prints a verdict + evidence, for a
human main-reviewer or a cron job to act on.

Why this exists in addition to the in-process watchdog
(tools/bsc_forward_capture.py's stall detector / reconnect backoff /
GlobalRateLimiter): the in-process watchdog can only reconnect a stalled
WS connection -- it cannot notice if the whole process has wedged, been
OOM-killed, or is spinning without ever reaching write_status() again. An
external, independent reader closes that gap: if BSC_FORWARD_CAPTURE_STATUS.json
itself stops updating, or its own reported last_header_age_sec has grown
past the threshold despite recent updates, this script says STALE.

Verdict logic (each check is independent and reported by name; the overall
verdict is the worst of them -- never a canned string):
  - status_file_missing / status_file_unreadable  -> STALE (can't prove liveness)
  - heartbeat_stale       -> STALE   (updated_at_utc itself is old: since R15-HBFIX
                                       the heartbeat is written by a thread
                                       decoupled from the main loop, so a stale
                                       heartbeat now means the process is
                                       genuinely hung/crashed, not just "the main
                                       loop was busy polling a large whitelist")
  - head_stale            -> STALE   (heartbeat is fresh, but watchdog.last_header_age_sec
                                       exceeds threshold: the *exact* "heartbeat
                                       ticks but data doesn't move" failure mode
                                       from the round-4 incident. R15-HBFIX2: also
                                       STALE, reason "no_header_since_start", when
                                       last_header_age_sec has NEVER been set at
                                       all -- i.e. zero headers processed since
                                       process start -- and process_started_at_utc
                                       shows the process has been running longer
                                       than stale_head_sec. Previously this cold-
                                       start-with-zero-headers case fell through as
                                       a blind-spot UNKNOWN/OK regardless of how
                                       long it had been running)
  - main_loop_stuck       -> STALE   (R15-HBFIX: heartbeat is fresh AND headers
                                       are still arriving, but
                                       watchdog.main_loop.main_loop_phase_duration_sec
                                       exceeds threshold: the main loop itself
                                       -- discover/http_poll/backfill -- has been
                                       stuck in one phase far longer than any
                                       real round should take, e.g. wedged inside
                                       a single blocking network call that the
                                       best-effort _stop_requested check cannot
                                       preempt)
  - reconnect_storm       -> WARN    (watchdog.reconnect_rate_per_min over threshold)
  - disk_guard_tripped    -> WARN    (segment writing halted on low disk)
  - truncated_segments_increased -> WARN (R18-O1: data/bsc_forward/manifest.json's
                                       truncated_segments list -- segments a hard
                                       kill/OOM-kill left with an incomplete gzip
                                       stream, see tools/bsc_forward_capture.py's
                                       SegmentManager -- grew since the last time
                                       this watchdog ran, per the small state file
                                       at --state-file. Compares counts, not a
                                       flat ">0" check: an already-known,
                                       already-investigated backlog of truncated
                                       segments should not WARN on every single
                                       5-minute tick forever, only when a NEW one
                                       appears)
  - none of the above     -> OK

Exit codes: 0 = OK, 1 = WARN, 2 = STALE, 3 = cannot determine (bad/missing file).

Usage:
  python3 tools/bsc_capture_watchdog.py \
      --status-file data/bsc_forward/../../reports/BSC_FORWARD_CAPTURE_STATUS.json \
      --stale-heartbeat-sec 180 --stale-head-sec 120 --reconnect-storm-per-min 10

Suitable for a cron job (silent unless non-OK, or pass --always-print):
  * * * * * python3 tools/bsc_capture_watchdog.py --status-file <path> --quiet-if-ok
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATUS_FILE = ROOT / "reports" / "BSC_FORWARD_CAPTURE_STATUS.json"
# R18-O1 (Q1 review): tools/bsc_forward_capture.py's SegmentManager records a
# leftover-from-a-hard-kill segment under manifest.json's truncated_segments
# list instead of sealed_segments (see its class docstring) -- that list
# growing is itself worth surfacing to this same external watchdog, since
# nothing else polls for it. DEFAULT_MANIFEST_FILE/DEFAULT_STATE_FILE back
# the truncated_segments_increased check further below.
DEFAULT_MANIFEST_FILE = ROOT / "data" / "bsc_forward" / "manifest.json"
DEFAULT_STATE_FILE = ROOT / "data" / "bsc_forward" / ".watchdog_state.json"

# Defaults are deliberately looser than the in-process watchdog's own
# stall_sec (30s default): this script polls on its own cadence (e.g. cron
# every 60s) and must not cry wolf over a single in-process reconnect that
# the capture already resolved on its own before this next check runs.
DEFAULT_STALE_HEARTBEAT_SEC = 180.0
DEFAULT_STALE_HEAD_SEC = 120.0
DEFAULT_RECONNECT_STORM_PER_MIN = 10.0
# R15-HBFIX: 2026-09-25 09:42 & 10:19 UTC false-positive watchdog restarts --
# root cause and the heartbeat-thread fix are in tools/bsc_forward_capture.py
# (see its DEFAULT_HEARTBEAT_INTERVAL_SEC comment). This threshold is this
# EXTERNAL script's own, independent judgment of how long the main loop may
# legitimately sit in one phase (discover/http_poll/backfill) before that
# itself counts as evidence of a real hang, now that a stale heartbeat alone
# no longer proves it. 900s (15min) is deliberately generous: at 236
# whitelist addresses / 8 per batch under the 0.2 req/s global rate limit, one
# poll_http_events round is ~150s: even several stacked slow rounds plus
# discover/backfill in the same iteration should not plausibly reach 900s
# unless the main loop is genuinely wedged (e.g. inside a single blocking
# network call that never returns).
DEFAULT_MAIN_LOOP_STUCK_SEC = 900.0
# R14-BSCERR: publicnode.com's eth_getLogs returns HTTP 403 for address
# arrays >= 10; before that fix, a failed HTTP poll round was recorded
# identically to a genuine "zero logs found" round, so this ratio-based
# check on http_coverage.recent_polls[].is_error is what actually surfaces
# it externally. Deliberately looser than a single failed round (a lone
# transient 403 that the in-process batch-halving retry already resolved
# should not by itself trip WARN).
DEFAULT_HTTP_POLL_ERROR_RATIO = 0.2
# Below this many recorded poll rounds, a failure ratio is not a meaningful
# statistic (see anti-falsification rule on degenerate small-n checks) --
# reported as DEGENERATE and excluded from the overall verdict rather than
# folded into a possibly-noisy WARN/OK.
DEFAULT_HTTP_POLL_ERROR_MIN_SAMPLES = 3

EXIT_OK = 0
EXIT_WARN = 1
EXIT_STALE = 2
EXIT_UNKNOWN = 3


def parse_iso8601(s: str) -> datetime:
    # Python's fromisoformat handles "...+00:00"; normalize a trailing "Z" first.
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def load_status(status_file: Path) -> Dict[str, Any]:
    with open(status_file, "r", encoding="utf-8") as f:
        return json.load(f)


def load_truncated_segment_count(manifest_file: Path) -> Optional[int]:
    """
    R18-O1: returns len(manifest["truncated_segments"]), or None if the
    manifest file does not exist or cannot be parsed. None is deliberately
    distinct from 0 -- "no manifest to read yet" must not be reported as
    "confirmed zero truncated segments" (see evaluate()'s truncated_segments
    check, which treats None as UNKNOWN rather than OK).
    """
    if not manifest_file.exists():
        return None
    try:
        with open(manifest_file, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        return len(manifest.get("truncated_segments", []) or [])
    except Exception:
        return None


def load_watchdog_state(state_file: Path) -> Dict[str, Any]:
    """Best-effort read of the small state file this watchdog persists
    between runs (currently just last_truncated_segments_count). A missing
    or corrupt state file is treated as "no prior state" rather than an
    error -- the truncated_segments check below already handles that as
    "establish a baseline this run, do not WARN retroactively"."""
    if not state_file.exists():
        return {}
    try:
        with open(state_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_watchdog_state_atomic(state_file: Path, state: Dict[str, Any]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_file.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    tmp.replace(state_file)


def evaluate(
    status: Dict[str, Any],
    now: datetime,
    stale_heartbeat_sec: float,
    stale_head_sec: float,
    reconnect_storm_per_min: float,
    http_poll_error_ratio: float = DEFAULT_HTTP_POLL_ERROR_RATIO,
    http_poll_error_min_samples: int = DEFAULT_HTTP_POLL_ERROR_MIN_SAMPLES,
    main_loop_stuck_sec: float = DEFAULT_MAIN_LOOP_STUCK_SEC,
    truncated_segments_count: Optional[int] = None,
    last_seen_truncated_segments_count: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Computes each check from the actual status payload and derives the
    overall verdict from those results -- no check's outcome or the overall
    verdict is a fixed string independent of the numbers being compared.

    truncated_segments_count / last_seen_truncated_segments_count (R18-O1):
    the only two inputs NOT read from `status` -- they come from
    data/bsc_forward/manifest.json's truncated_segments list and this
    watchdog's own small state file (see load_truncated_segment_count() /
    load_watchdog_state(), wired together by main()), because that
    information lives in the capture's manifest, not its heartbeat status
    file. Passed as plain values here (rather than read inside evaluate())
    so this function stays a pure, easily-unit-tested function of its
    arguments like every other check below.
    """
    checks: Dict[str, Dict[str, Any]] = {}
    reasons: List[str] = []
    suggested_actions: List[str] = []

    updated_at_raw = status.get("updated_at_utc")
    heartbeat_age_sec: Optional[float] = None
    if updated_at_raw:
        try:
            updated_at = parse_iso8601(str(updated_at_raw))
            heartbeat_age_sec = (now - updated_at).total_seconds()
        except Exception as e:
            checks["heartbeat_stale"] = {
                "status": "STALE",
                "detail": f"updated_at_utc={updated_at_raw!r} unparseable: {type(e).__name__}: {e}",
            }
            reasons.append("heartbeat_stale")
            suggested_actions.append(
                "status file has an unparseable updated_at_utc; treat as unknown/dead and inspect the raw file"
            )
    else:
        checks["heartbeat_stale"] = {
            "status": "STALE",
            "detail": "status file has no updated_at_utc field",
        }
        reasons.append("heartbeat_stale")
        suggested_actions.append("status file missing updated_at_utc; capture may be writing an unexpected schema")

    if heartbeat_age_sec is not None:
        is_stale = heartbeat_age_sec > stale_heartbeat_sec
        checks["heartbeat_stale"] = {
            "status": "STALE" if is_stale else "OK",
            "heartbeat_age_sec": round(heartbeat_age_sec, 1),
            "threshold_sec": stale_heartbeat_sec,
            "detail": (
                f"updated_at_utc is {heartbeat_age_sec:.1f}s old vs threshold {stale_heartbeat_sec:.1f}s "
                f"(diff={heartbeat_age_sec - stale_heartbeat_sec:+.1f}s)"
            ),
        }
        if is_stale:
            reasons.append("heartbeat_stale")
            suggested_actions.append(
                "the status file itself has not been updated recently: the capture process is likely hung, "
                "crashed, or was never started. Check `ps`/`systemctl`/PID file and consider restarting it."
            )

    watchdog = status.get("watchdog") or {}
    last_header_age_sec = watchdog.get("last_header_age_sec")
    if last_header_age_sec is None:
        # R15-HBFIX2 smoke-test finding: a second capture process on the same
        # publicnode IP whose WS never received a single header (
        # last_header_age_sec stays null forever, since last_header_at is
        # never set) was reported OK here, because this branch used to be a
        # flat UNKNOWN regardless of how long the process had been running --
        # "never seen a header" and "just started, too early to say" were
        # indistinguishable. Fix: read process_started_at_utc (added
        # alongside this fix in tools/bsc_forward_capture.py) and, if the
        # process has been running longer than stale_head_sec with STILL no
        # header ever processed, that is itself proof of staleness -- no
        # different in effect from a head that stopped advancing.
        process_started_at_raw = status.get("process_started_at_utc")
        if not process_started_at_raw:
            checks["head_stale"] = {
                "status": "UNKNOWN",
                "detail": (
                    "watchdog.last_header_age_sec is null (no header processed yet) and "
                    "status.process_started_at_utc is absent -- upgrade the capture code to "
                    "tell 'never started' apart from 'started long ago, still zero headers'"
                ),
            }
        else:
            try:
                process_started_at = parse_iso8601(str(process_started_at_raw))
                process_age_sec = (now - process_started_at).total_seconds()
            except Exception as e:
                checks["head_stale"] = {
                    "status": "UNKNOWN",
                    "detail": f"process_started_at_utc={process_started_at_raw!r} unparseable: {type(e).__name__}: {e}",
                }
                process_age_sec = None
            if process_age_sec is not None:
                is_stale = process_age_sec > stale_head_sec
                checks["head_stale"] = {
                    "status": "STALE" if is_stale else "OK",
                    "last_header_age_sec": None,
                    "process_age_sec": round(process_age_sec, 1),
                    "threshold_sec": stale_head_sec,
                    "reason": "no_header_since_start" if is_stale else None,
                    "detail": (
                        f"no header ever processed; process_age_sec={process_age_sec:.1f}s vs "
                        f"threshold {stale_head_sec:.1f}s (diff={process_age_sec - stale_head_sec:+.1f}s)"
                    ),
                }
                if is_stale:
                    reasons.append("head_stale")
                    suggested_actions.append(
                        "no_header_since_start: the process has been running for "
                        f"{process_age_sec:.1f}s (> {stale_head_sec:.1f}s threshold) and has NEVER "
                        "processed a single block header -- this is not a transient startup delay "
                        "any more. Check the WS endpoint/subscription (a duplicate process on the "
                        "same source IP competing for the endpoint's connection limit is one known "
                        "cause) rather than assuming it will eventually recover on its own."
                    )
                else:
                    checks["head_stale"]["detail"] += " (still within startup grace period, no header yet)"
    else:
        is_stale = float(last_header_age_sec) > stale_head_sec
        checks["head_stale"] = {
            "status": "STALE" if is_stale else "OK",
            "last_header_age_sec": last_header_age_sec,
            "threshold_sec": stale_head_sec,
            "detail": (
                f"last_header_age_sec={last_header_age_sec:.1f}s vs threshold {stale_head_sec:.1f}s "
                f"(diff={last_header_age_sec - stale_head_sec:+.1f}s)"
            ),
        }
        if is_stale:
            reasons.append("head_stale")
            suggested_actions.append(
                "the heartbeat is updating but no real block header has been processed in a while -- this is "
                "the 'heartbeat ticks, data doesn't move' failure mode. The in-process watchdog should already "
                "be attempting reconnects (see watchdog.reconnect_events_recent below); if this persists across "
                "several checks, the endpoint itself may be down or the process should be restarted."
            )

    reconnect_rate = watchdog.get("reconnect_rate_per_min")
    if reconnect_rate is not None:
        is_storm = float(reconnect_rate) > reconnect_storm_per_min
        checks["reconnect_storm"] = {
            "status": "WARN" if is_storm else "OK",
            "reconnect_rate_per_min": reconnect_rate,
            "threshold_per_min": reconnect_storm_per_min,
            "detail": (
                f"reconnect_rate_per_min={reconnect_rate:.2f} vs threshold {reconnect_storm_per_min:.2f} "
                f"(diff={reconnect_rate - reconnect_storm_per_min:+.2f})"
            ),
        }
        if is_storm:
            reasons.append("reconnect_storm")
            suggested_actions.append(
                "reconnects are occurring faster than the storm threshold. Check watchdog.global_rate_limiter "
                "in the status file for observed_rate_per_sec vs max_rate_per_sec; if the global rate limiter's "
                "own observed rate looks correct, this may just be genuine endpoint instability rather than a "
                "code-level storm -- inspect stall_events_recent/reconnect_events_recent for the actual reasons."
            )
    else:
        checks["reconnect_storm"] = {
            "status": "UNKNOWN",
            "detail": "watchdog.reconnect_rate_per_min absent -- upgrade the capture code",
        }

    # R15-HBFIX: main-loop liveness, independent of heartbeat_stale above --
    # since the heartbeat is now written by its own thread (see
    # tools/bsc_forward_capture.py's _heartbeat_loop), a fresh heartbeat no
    # longer proves the MAIN LOOP (discover/http_poll/backfill) itself is
    # making progress; this check reads that loop's own liveness fields
    # directly, computed fresh at heartbeat-write time on the capture side.
    main_loop = status.get("watchdog", {}).get("main_loop") if isinstance(status.get("watchdog"), dict) else None
    if not isinstance(main_loop, dict):
        checks["main_loop_stuck"] = {
            "status": "UNKNOWN",
            "detail": "watchdog.main_loop absent -- upgrade the capture code (pre-R15-HBFIX schema)",
        }
    else:
        phase = main_loop.get("main_loop_phase")
        phase_duration_sec = main_loop.get("main_loop_phase_duration_sec")
        if phase is None or phase_duration_sec is None:
            checks["main_loop_stuck"] = {
                "status": "UNKNOWN",
                "detail": "watchdog.main_loop.main_loop_phase / main_loop_phase_duration_sec missing",
                "main_loop": main_loop,
            }
        elif phase == "idle":
            checks["main_loop_stuck"] = {
                "status": "OK",
                "main_loop_phase": phase,
                "main_loop_phase_duration_sec": phase_duration_sec,
                "detail": f"main_loop_phase=idle (not inside discover/http_poll/backfill)",
            }
        else:
            is_stuck = float(phase_duration_sec) > main_loop_stuck_sec
            checks["main_loop_stuck"] = {
                "status": "STALE" if is_stuck else "OK",
                "main_loop_phase": phase,
                "main_loop_phase_duration_sec": phase_duration_sec,
                "threshold_sec": main_loop_stuck_sec,
                "detail": (
                    f"main_loop_phase={phase} has run for {float(phase_duration_sec):.1f}s vs "
                    f"threshold {main_loop_stuck_sec:.1f}s (diff={float(phase_duration_sec) - main_loop_stuck_sec:+.1f}s)"
                ),
            }
            if is_stuck:
                reasons.append("main_loop_stuck")
                suggested_actions.append(
                    f"the main loop has been stuck inside phase={phase!r} for "
                    f"{float(phase_duration_sec):.1f}s (> {main_loop_stuck_sec:.1f}s threshold) even though "
                    "the heartbeat thread is still writing this status file. The heartbeat/conn-worker "
                    "threads being alive does not by itself prove discover/http_poll/backfill are making "
                    "progress -- inspect main_loop.last_http_poll_duration_sec / last_discover_duration_sec / "
                    "last_backfill_duration_sec for the most recent COMPLETED round's timing, and consider a "
                    "restart if this persists across several checks."
                )

    disk_guard_tripped = bool(status.get("disk_guard_tripped", False))
    checks["disk_guard"] = {
        "status": "WARN" if disk_guard_tripped else "OK",
        "disk_guard_tripped": disk_guard_tripped,
        "free_disk_gb": status.get("free_disk_gb"),
        "min_free_gb_threshold": status.get("min_free_gb_threshold"),
    }
    if disk_guard_tripped:
        reasons.append("disk_guard_tripped")
        suggested_actions.append(
            "disk guard has halted segment writing (free disk below threshold). Free up disk space; no data is "
            "being lost by the guard itself, but nothing new is being captured until space is freed."
        )

    # R18-O1: truncated_segments_increased -- see load_truncated_segment_count()
    # and this function's docstring for where these two numbers come from.
    if truncated_segments_count is None:
        checks["truncated_segments"] = {
            "status": "UNKNOWN",
            "detail": "data/bsc_forward/manifest.json absent/unreadable, or --manifest-file not configured",
        }
    elif last_seen_truncated_segments_count is None:
        # First run ever (no state file yet): establish a baseline rather
        # than WARN retroactively for segments this watchdog was never asked
        # about before -- main() persists this count as the new baseline
        # immediately after evaluate() returns, so the NEXT run compares
        # against it.
        checks["truncated_segments"] = {
            "status": "OK",
            "truncated_segments_count": truncated_segments_count,
            "last_seen_count": None,
            "detail": (
                f"no prior state file -- {truncated_segments_count} truncated segment(s) recorded now become "
                "this watchdog's baseline; future increases will WARN"
            ),
        }
    else:
        increased = truncated_segments_count > last_seen_truncated_segments_count
        checks["truncated_segments"] = {
            "status": "WARN" if increased else "OK",
            "truncated_segments_count": truncated_segments_count,
            "last_seen_count": last_seen_truncated_segments_count,
            "detail": (
                f"truncated_segments_count={truncated_segments_count} vs last_seen={last_seen_truncated_segments_count} "
                f"(diff={truncated_segments_count - last_seen_truncated_segments_count:+d})"
            ),
        }
        if increased:
            reasons.append("truncated_segments_increased")
            suggested_actions.append(
                "manifest.json's truncated_segments count grew since the last watchdog run: at least one BSC "
                "segment was recovered with an incomplete gzip stream (a hard kill/OOM-kill/crash mid-write -- "
                "see tools/bsc_forward_capture.py's SegmentManager class docstring). No data was silently "
                "accepted as complete (it is recorded under truncated_segments, not sealed_segments), but the "
                "underlying interruption cause is worth investigating; inspect the new entries' filenames in "
                "manifest.json and cross-reference the capture's own logs around their recovered_at_utc times."
            )

    # R14-BSCERR: HTTP poll failure ratio (recent_polls[].is_error), plus the
    # same endpoint's overall errors/requests ratio read alongside it for
    # context. Both numbers are read from the status payload as-is -- neither
    # is asserted true/false by a fixed string, only by the comparison below.
    http_coverage = status.get("http_coverage") or {}
    recent_polls = http_coverage.get("recent_polls")

    endpoint_metrics = status.get("endpoint_metrics") or {}
    ep_requests = endpoint_metrics.get("requests")
    ep_errors = endpoint_metrics.get("errors")
    if ep_requests is None or ep_errors is None:
        endpoint_error_ratio = None
        endpoint_ratio_detail = "endpoint_metrics.requests/errors absent -- upgrade the capture code"
    elif ep_requests == 0:
        endpoint_error_ratio = None
        endpoint_ratio_detail = "无法折算，原因是 endpoint_metrics.requests=0（分母为零）"
    else:
        endpoint_error_ratio = ep_errors / ep_requests
        endpoint_ratio_detail = (
            f"endpoint_metrics errors/requests={ep_errors}/{ep_requests}={endpoint_error_ratio:.4f}"
        )

    if recent_polls is None:
        checks["http_poll_errors"] = {
            "status": "UNKNOWN",
            "detail": "status.http_coverage.recent_polls absent -- upgrade the capture code",
            "endpoint_error_ratio": endpoint_error_ratio,
            "endpoint_error_ratio_detail": endpoint_ratio_detail,
        }
    else:
        total_polls = len(recent_polls)
        failed_polls = sum(1 for p in recent_polls if p.get("is_error"))
        if total_polls == 0:
            checks["http_poll_errors"] = {
                "status": "UNKNOWN",
                "total_polls": 0,
                "detail": "no HTTP poll rounds recorded yet (http_coverage.recent_polls is empty)",
                "endpoint_error_ratio": endpoint_error_ratio,
                "endpoint_error_ratio_detail": endpoint_ratio_detail,
            }
        elif total_polls < http_poll_error_min_samples:
            checks["http_poll_errors"] = {
                "status": "DEGENERATE",
                "total_polls": total_polls,
                "failed_polls": failed_polls,
                "min_samples_threshold": http_poll_error_min_samples,
                "detail": (
                    f"only {total_polls} poll round(s) recorded (failed={failed_polls}), below the "
                    f"{http_poll_error_min_samples}-sample minimum -- failure ratio would not be a "
                    "meaningful statistic yet, excluded from the overall verdict"
                ),
                "endpoint_error_ratio": endpoint_error_ratio,
                "endpoint_error_ratio_detail": endpoint_ratio_detail,
            }
        else:
            ratio = failed_polls / total_polls
            is_warn = ratio > http_poll_error_ratio
            checks["http_poll_errors"] = {
                "status": "WARN" if is_warn else "OK",
                "total_polls": total_polls,
                "failed_polls": failed_polls,
                "failed_ratio": round(ratio, 4),
                "threshold_ratio": http_poll_error_ratio,
                "detail": (
                    f"failed_polls/total_polls={failed_polls}/{total_polls}={ratio:.4f} vs threshold "
                    f"{http_poll_error_ratio:.4f} (diff={ratio - http_poll_error_ratio:+.4f}); {endpoint_ratio_detail}"
                ),
                "endpoint_error_ratio": endpoint_error_ratio,
                "endpoint_error_ratio_detail": endpoint_ratio_detail,
            }
            if is_warn:
                reasons.append("http_poll_errors")
                suggested_actions.append(
                    "HTTP poll rounds are failing above the threshold ratio -- inspect "
                    "http_coverage.recent_polls[].error_samples for http_status/message and check "
                    "effective_http_address_batch in the status file (it should already be shrinking "
                    "on repeated 403s from a large eth_getLogs address array). endpoint_metrics "
                    "errors/requests is reported alongside for the same endpoint's long-run error "
                    "rate but does not by itself change this verdict."
                )

    if "head_stale" in reasons or "heartbeat_stale" in reasons or "main_loop_stuck" in reasons:
        overall = "STALE"
    elif reasons:
        overall = "WARN"
    else:
        overall = "OK"

    return {
        "overall": overall,
        "reasons": reasons,
        "suggested_actions": suggested_actions,
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read-only external watchdog for the BSC forward capture status file. "
        "Never signals or otherwise touches the capture process -- prints a verdict and evidence only.",
    )
    parser.add_argument("--status-file", type=Path, default=DEFAULT_STATUS_FILE)
    parser.add_argument(
        "--manifest-file", type=Path, default=DEFAULT_MANIFEST_FILE,
        help=f"BSC forward-capture manifest.json, read for truncated_segments (default: {DEFAULT_MANIFEST_FILE})",
    )
    parser.add_argument(
        "--state-file", type=Path, default=DEFAULT_STATE_FILE,
        help=(
            "Where this watchdog persists the last-seen truncated_segments count between runs "
            f"(default: {DEFAULT_STATE_FILE})"
        ),
    )
    parser.add_argument("--stale-heartbeat-sec", type=float, default=DEFAULT_STALE_HEARTBEAT_SEC)
    parser.add_argument("--stale-head-sec", type=float, default=DEFAULT_STALE_HEAD_SEC)
    parser.add_argument("--reconnect-storm-per-min", type=float, default=DEFAULT_RECONNECT_STORM_PER_MIN)
    parser.add_argument(
        "--http-poll-error-ratio", type=float, default=DEFAULT_HTTP_POLL_ERROR_RATIO,
        help=f"WARN when the fraction of failed HTTP poll rounds (http_coverage.recent_polls[].is_error) "
             f"exceeds this ratio (default: {DEFAULT_HTTP_POLL_ERROR_RATIO})",
    )
    parser.add_argument(
        "--http-poll-error-min-samples", type=int, default=DEFAULT_HTTP_POLL_ERROR_MIN_SAMPLES,
        help="Minimum recorded poll rounds before the failure ratio is judged instead of reported "
             f"DEGENERATE (default: {DEFAULT_HTTP_POLL_ERROR_MIN_SAMPLES})",
    )
    parser.add_argument(
        "--main-loop-stuck-sec", type=float, default=DEFAULT_MAIN_LOOP_STUCK_SEC,
        help="R15-HBFIX: STALE when watchdog.main_loop.main_loop_phase is not idle and its "
             f"main_loop_phase_duration_sec exceeds this many seconds (default: {DEFAULT_MAIN_LOOP_STUCK_SEC})",
    )
    parser.add_argument("--json", action="store_true", help="Print the full evaluation as JSON instead of a human summary")
    parser.add_argument(
        "--quiet-if-ok", action="store_true",
        help="Print nothing (still sets exit code) when the overall verdict is OK -- convenient for cron",
    )
    parser.add_argument(
        "--now", type=str, default=None,
        help="ISO 8601 UTC timestamp to use as 'now' instead of the real wall clock (e.g. "
             "'2026-09-27T12:00:00Z'). For deterministic testing only -- a real run should never "
             "pass this, since every freshness check below is measured against it.",
    )
    args = parser.parse_args()

    if not args.status_file.exists():
        result = {
            "overall": "UNKNOWN",
            "reasons": ["status_file_missing"],
            "suggested_actions": [
                f"status file {args.status_file} does not exist. If the capture was just started, this is "
                "expected until its first write_status() call; otherwise it likely never started or is writing "
                "to a different path."
            ],
            "checks": {},
        }
        print(json.dumps(result, indent=2) if args.json else f"STATUS_UNKNOWN: {result['suggested_actions'][0]}")
        return EXIT_UNKNOWN

    try:
        status = load_status(args.status_file)
    except Exception as e:
        result = {
            "overall": "UNKNOWN",
            "reasons": ["status_file_unreadable"],
            "suggested_actions": [f"failed to parse {args.status_file} as JSON: {type(e).__name__}: {e}"],
            "checks": {},
        }
        print(json.dumps(result, indent=2) if args.json else f"STATUS_UNKNOWN: {result['suggested_actions'][0]}")
        return EXIT_UNKNOWN

    # Q1 review of PR #64 (ported to main): defaults to the real wall clock,
    # exactly as before -- --now exists solely so a test can pin "now" to a
    # fixed instant instead of comparing a hardcoded fixture timestamp
    # against whatever the real clock happens to be when the test runs
    # (which silently starts failing once real time drifts far enough past
    # that hardcoded value -- see tools/test_bsc_capture_watchdog.py).
    now = parse_iso8601(args.now) if args.now else datetime.now(timezone.utc)

    # R18-O1: truncated_segments_increased -- read-only against the manifest
    # (never touches the capture's own files), and the ONLY state this
    # otherwise-stateless watchdog persists between runs.
    truncated_segments_count = load_truncated_segment_count(args.manifest_file)
    prior_state = load_watchdog_state(args.state_file)
    last_seen_truncated_segments_count = prior_state.get("last_truncated_segments_count")

    result = evaluate(
        status,
        now,
        stale_heartbeat_sec=args.stale_heartbeat_sec,
        stale_head_sec=args.stale_head_sec,
        reconnect_storm_per_min=args.reconnect_storm_per_min,
        http_poll_error_ratio=args.http_poll_error_ratio,
        http_poll_error_min_samples=args.http_poll_error_min_samples,
        main_loop_stuck_sec=args.main_loop_stuck_sec,
        truncated_segments_count=truncated_segments_count,
        last_seen_truncated_segments_count=last_seen_truncated_segments_count,
    )

    if truncated_segments_count is not None:
        try:
            save_watchdog_state_atomic(
                args.state_file,
                {
                    "last_truncated_segments_count": truncated_segments_count,
                    "last_checked_at_utc": now.isoformat(),
                },
            )
        except Exception as e:
            # Never let state-file bookkeeping itself turn into the reason
            # this read-only watchdog fails -- the verdict above is already
            # computed and correct for this run regardless.
            print(f"[bsc_capture_watchdog] WARNING: failed to persist {args.state_file}: {type(e).__name__}: {e}", file=sys.stderr)

    if args.quiet_if_ok and result["overall"] == "OK":
        pass
    elif args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"{result['overall']}: reasons={result['reasons'] or ['none']}")
        for name, chk in result["checks"].items():
            print(f"  - {name}: {chk.get('status')} :: {chk.get('detail', chk)}")
        for action in result["suggested_actions"]:
            print(f"  suggested action: {action}")

    return {"OK": EXIT_OK, "WARN": EXIT_WARN, "STALE": EXIT_STALE}.get(result["overall"], EXIT_UNKNOWN)


if __name__ == "__main__":
    sys.exit(main())
