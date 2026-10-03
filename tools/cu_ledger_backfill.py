#!/usr/bin/env python3
"""
tools/cu_ledger_backfill.py: R15-RADARFIX one-time backfill of
tools/cu_ledger.py from existing per-workspace CU audit files.

Problem: tools/alchemy_audit_client.py (RH mainnet key1) and
tools/bsc_alchemy_client.py (BSC key2) each write an append-only audit
JSONL scoped to whatever checkout's ROOT they were imported from
(reports/audit8/RPC_REQUEST_AUDIT.jsonl and
reports/audit8/BSC_ALCHEMY_AUDIT.jsonl respectively). On this machine that
means dozens of independent worktree checkouts under
~/Documents/ChatGPT/work/ATS_*_wt/ and ATS_*_chk/ (plus the production
checkout and ~/Documents/ChatGPT/work/BSC_MEV_RADAR) each potentially hold
a REAL, independently-accumulated slice of the SAME physical key's
month-to-date usage -- a monthly guard that reads only one such file (as
tools/rh_radar_hourly.py's compute_monthly_cu_guard() did before this
ledger) undercounts the true total.

This script finds every such audit file under the given search root(s),
DEDUPLICATES by content hash (many worktree checkouts hold a byte-identical
copy of the SAME historical snapshot, made once at `git worktree add` time
and never touched again -- these must be counted ONCE, not once per
worktree, or the backfill would fabricate CU usage that never happened),
sums each DISTINCT file's cu_cost entries that fall in the current UTC
calendar month, groups by key_env (the API key's environment-variable
NAME, resolved from the audit records' own "endpoint_alias" field via a
small fixed table -- never the key value, which never appears in these
audit files in the first place), and either prints that summary (the
default, --dry-run-equivalent; nothing is written) or, with --apply,
writes one tools.cu_ledger.record() row per distinct contributing file
(skipping any file whose exact path is already present as a `source` in
the ledger, so a re-run of --apply is idempotent rather than double
counting).

Zero RPC, zero network. Read-only unless --apply is passed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import cu_ledger

# Filenames this script recognizes as CU audit logs, and the fixed
# endpoint_alias -> key_env table used to attribute their contents. An
# alias not in this table is NEVER silently folded into a known key_env --
# it is reported under "UNKNOWN_ALIAS:<alias>" so a human decides how (or
# whether) to attribute it, rather than this script guessing.
AUDIT_FILENAMES = ("RPC_REQUEST_AUDIT.jsonl", "BSC_ALCHEMY_AUDIT.jsonl")

ALIAS_TO_KEY_ENV: Dict[str, str] = {
    # tools/alchemy_audit_client.py's AlchemyAuditClient -- see its
    # call_raw(): audit_entry["endpoint_alias"] is always this literal,
    # regardless of whether the key value came from ATS_ALCHEMY_KEY1 or
    # the ATS_ALCHEMY_RH_KEY fallback env var (both name the same physical
    # key), so "ATS_ALCHEMY_KEY1" is the canonical ledger identifier.
    "alchemy-rh-key1": "ATS_ALCHEMY_KEY1",
    # tools/bsc_alchemy_client.py's BSC client -- ENDPOINT_ALIAS constant.
    # A DIFFERENT physical key (ATS_ALCHEMY_BSC_KEY / ATS_ALCHEMY_KEY2) on
    # a deliberately separate quota (see that module's own docstring) --
    # included here for completeness/visibility only. Wiring
    # tools/rh_radar_hourly.py's guard to consult this key_env is
    # explicitly OUT OF SCOPE for R15-RADARFIX (see task record); see this
    # script's --help / the accompanying report for the BSC call sites
    # that would need to opt in if that scope is ever extended.
    "alchemy-bsc-key2": "ATS_ALCHEMY_KEY2",
}

DEFAULT_SEARCH_ROOTS = (
    Path.home() / "Documents" / "ChatGPT" / "work",
    Path.home() / "r14_artifacts",
)


def find_audit_files(search_roots: List[Path]) -> List[Path]:
    """
    Recursively finds every file under search_roots whose basename is one
    of AUDIT_FILENAMES. Symlinks are not followed specially (Path.rglob
    does not traverse symlinked directories on most platforms, so a
    worktree that symlinks into another's reports/ dir is walked once via
    whichever path rglob reaches first -- content-hash dedup below handles
    the resulting duplicate path regardless).
    """
    found: List[Path] = []
    for root in search_roots:
        if not root.is_dir():
            continue
        for name in AUDIT_FILENAMES:
            found.extend(root.rglob(name))
    # Stable, deterministic order (lexicographic by path) so "first-seen"
    # canonical-file selection in dedup_by_content() below is reproducible
    # run to run, not dependent on filesystem iteration order.
    return sorted(set(found))


def sha256_of_file(path: Path, chunk_size: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def dedup_by_content(paths: List[Path]) -> Dict[str, Any]:
    """
    Groups paths by sha256 content hash. Returns
    {"canonical": [Path, ...], "duplicates": {str(canonical_path): [str(dup_path), ...]}}.
    The canonical file for each hash group is the lexicographically first
    path (paths is already sorted) -- an arbitrary but deterministic and
    auditable choice; which specific worktree "owns" the canonical copy has
    no bearing on the CU sum, since all copies in a group are byte-identical.
    Unreadable files are excluded entirely and reported separately under
    "unreadable" (never silently dropped from the summary).
    """
    by_hash: Dict[str, List[Path]] = defaultdict(list)
    unreadable: List[Dict[str, str]] = []
    for p in paths:
        try:
            digest = sha256_of_file(p)
        except Exception as e:
            unreadable.append({"path": str(p), "reason": str(e)})
            continue
        by_hash[digest].append(p)

    canonical: List[Path] = []
    duplicates: Dict[str, List[str]] = {}
    for digest, group in by_hash.items():
        group_sorted = sorted(group)
        canon = group_sorted[0]
        canonical.append(canon)
        if len(group_sorted) > 1:
            duplicates[str(canon)] = [str(p) for p in group_sorted[1:]]

    return {
        "canonical": sorted(canonical),
        "duplicates": duplicates,
        "unreadable": unreadable,
    }


def _line_dedup_key(rec: Dict[str, Any]) -> tuple:
    """
    A composite key identifying a single real RPC call as uniquely as the
    audit record allows: (timestamp_utc, endpoint_alias, method, params,
    response_sha256). Two lines sharing this full tuple are treated as the
    SAME logged event, not two independent calls -- this is what lets
    sum_month_to_date_by_key_env() correctly handle files that are not
    exact full-file duplicates of each other but DO share a common
    historical prefix (e.g. several worktree checkouts seeded from the same
    snapshot, one of which later had genuinely new calls appended -- see
    build_backfill_summary()'s module-level seen_line_keys global dedup).
    response_sha256 is included specifically because it is the one field
    that would differ between two calls that coincidentally share the same
    timestamp/method/params but returned different on-chain data.
    """
    return (
        rec.get("timestamp_utc"),
        rec.get("endpoint_alias"),
        rec.get("method"),
        json.dumps(rec.get("params"), sort_keys=True, default=str),
        rec.get("response_sha256"),
    )


def sum_month_to_date_by_key_env(
    path: Path, now_utc: datetime, seen_line_keys: Optional[set] = None
) -> Dict[str, Any]:
    """
    Reads one audit JSONL file and returns, per key_env resolved from each
    line's endpoint_alias, the sum of cu_cost for lines whose timestamp_utc
    falls in the same UTC calendar month as now_utc, plus a matching line
    count. Lines missing timestamp_utc/cu_cost/endpoint_alias, or with an
    unparseable timestamp, are skipped (counted in "lines_skipped", never
    silently absorbed into a total). An alias not in ALIAS_TO_KEY_ENV is
    attributed to "UNKNOWN_ALIAS:<alias>", never dropped and never folded
    into a known key_env.

    seen_line_keys: an OPTIONAL, CALLER-OWNED set (see _line_dedup_key) used
    for GLOBAL, cross-file, line-level dedup -- required to correctly
    handle worktree checkouts whose audit file is not a full-file duplicate
    of another's but DOES share a real historical prefix with it (a file-
    content-hash dedup pass alone, see dedup_by_content(), only catches
    FULLY identical files and would otherwise double-count that shared
    prefix once per file that contains it). A line whose dedup key is
    already in seen_line_keys is counted in "lines_deduped_cross_file" and
    excluded from this file's own cu/line sums; if seen_line_keys is None,
    no cross-file dedup is applied (every line in this single file is
    summed on its own, e.g. for standalone single-file inspection).
    """
    per_key_env_cu: Dict[str, float] = defaultdict(float)
    per_key_env_lines: Dict[str, int] = defaultdict(int)
    lines_seen = 0
    lines_skipped = 0
    lines_deduped_cross_file = 0
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line:
                    continue
                lines_seen += 1
                try:
                    rec = json.loads(line)
                    ts_raw = rec.get("timestamp_utc")
                    cu_cost = rec.get("cu_cost")
                    alias = rec.get("endpoint_alias")
                    if ts_raw is None or cu_cost is None or alias is None:
                        lines_skipped += 1
                        continue
                    ts = datetime.fromisoformat(ts_raw)
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    if ts.year != now_utc.year or ts.month != now_utc.month:
                        continue
                    if seen_line_keys is not None:
                        dedup_key = _line_dedup_key(rec)
                        if dedup_key in seen_line_keys:
                            lines_deduped_cross_file += 1
                            continue
                        seen_line_keys.add(dedup_key)
                    key_env = ALIAS_TO_KEY_ENV.get(alias, f"UNKNOWN_ALIAS:{alias}")
                    per_key_env_cu[key_env] += float(cu_cost)
                    per_key_env_lines[key_env] += 1
                except Exception:
                    lines_skipped += 1
                    continue
    except Exception as e:
        return {
            "path": str(path),
            "readable": False,
            "reason": str(e),
            "per_key_env_cu": {},
            "per_key_env_lines": {},
            "lines_seen": 0,
            "lines_skipped": 0,
            "lines_deduped_cross_file": 0,
        }

    return {
        "path": str(path),
        "readable": True,
        "reason": None,
        "per_key_env_cu": dict(per_key_env_cu),
        "per_key_env_lines": dict(per_key_env_lines),
        "lines_seen": lines_seen,
        "lines_skipped": lines_skipped,
        "lines_deduped_cross_file": lines_deduped_cross_file,
    }


def build_backfill_summary(
    search_roots: List[Path], now_utc: Optional[datetime] = None
) -> Dict[str, Any]:
    now_utc = now_utc or datetime.now(timezone.utc)
    all_paths = find_audit_files(search_roots)
    dedup = dedup_by_content(all_paths)

    # R15-RADARFIX: file-content-hash dedup (dedup["canonical"]) only
    # catches FULLY byte-identical files. A worktree checkout whose audit
    # file shares a real historical PREFIX with another's (e.g. seeded from
    # the same snapshot, then genuinely grew with new appended calls) is
    # NOT byte-identical to that snapshot, so it survives file-level dedup
    # as its own "canonical" entry -- but its shared prefix lines are the
    # SAME real historical events as the snapshot's, and must not be
    # summed twice. seen_line_keys is a single set shared across every
    # canonical file's sum_month_to_date_by_key_env() call below, so a line
    # already attributed to an earlier-processed file (processed in the
    # sorted/deterministic canonical-path order) is skipped, not double
    # counted, wherever else it also appears.
    seen_line_keys: set = set()
    per_file_results = [
        sum_month_to_date_by_key_env(p, now_utc, seen_line_keys=seen_line_keys)
        for p in dedup["canonical"]
    ]

    totals_by_key_env: Dict[str, float] = defaultdict(float)
    files_by_key_env: Dict[str, int] = defaultdict(int)
    lines_by_key_env: Dict[str, int] = defaultdict(int)
    for r in per_file_results:
        for key_env, cu in r["per_key_env_cu"].items():
            totals_by_key_env[key_env] += cu
            files_by_key_env[key_env] += 1
            lines_by_key_env[key_env] += r["per_key_env_lines"].get(key_env, 0)

    return {
        "schema_version": "ats-cu-ledger-backfill/1.0",
        # Use the injected now_utc, not a fresh wall-clock read:
        # apply_backfill() uses generated_at_utc as each ledger row's ts, so
        # it must fall in the same calendar month as "month" below.
        "generated_at_utc": now_utc.isoformat(),
        "month": f"{now_utc.year:04d}-{now_utc.month:02d}",
        "search_roots": [str(r) for r in search_roots],
        "audit_files_found_total": len(all_paths),
        "audit_files_distinct_by_content": len(dedup["canonical"]),
        "duplicate_groups": dedup["duplicates"],
        "unreadable_files": dedup["unreadable"],
        "per_file_results": per_file_results,
        "totals_by_key_env": dict(totals_by_key_env),
        "files_contributing_by_key_env": dict(files_by_key_env),
        "lines_summed_by_key_env": dict(lines_by_key_env),
    }


def apply_backfill(summary: Dict[str, Any], ledger_file: Path) -> Dict[str, Any]:
    """
    Writes one cu_ledger.record() row per (distinct file, key_env) pair in
    summary["per_file_results"] that has a non-zero month-to-date CU sum
    for that key_env -- SKIPPING any (key_env, source=file path) pair
    already present in the ledger, so re-running --apply is idempotent
    (never double-counts the same file twice). ts is set to
    generated_at_utc (the backfill run time), not a per-line timestamp,
    since this writes one AGGREGATE row per file, not one row per original
    RPC call.
    """
    existing_sources = set()
    if ledger_file.is_file():
        with open(ledger_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    existing_sources.add((rec.get("key_env"), rec.get("source")))
                except Exception:
                    continue

    written = []
    skipped_already_present = []
    ts = datetime.fromisoformat(summary["generated_at_utc"])
    for file_result in summary["per_file_results"]:
        path = file_result["path"]
        for key_env, cu in file_result["per_key_env_cu"].items():
            if cu <= 0:
                continue
            if (key_env, path) in existing_sources:
                skipped_already_present.append({"key_env": key_env, "source": path})
                continue
            entry = cu_ledger.record(
                key_env, cu, source=path, ts=ts, ledger_file=ledger_file
            )
            written.append(entry)

    return {"written_count": len(written), "written": written, "skipped_already_present": skipped_already_present}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "R15-RADARFIX one-time backfill of tools/cu_ledger.py from existing "
            "per-workspace CU audit files. Dry-run by default (prints the "
            "per-key_env month-to-date summary; writes nothing). --apply writes "
            "the summarized totals to the shared ledger."
        )
    )
    parser.add_argument(
        "--search-root",
        action="append",
        dest="search_roots",
        default=None,
        help=(
            "Directory to search for RPC_REQUEST_AUDIT.jsonl / BSC_ALCHEMY_AUDIT.jsonl "
            "(repeatable). Default: "
            + ", ".join(str(r) for r in DEFAULT_SEARCH_ROOTS)
        ),
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write the summarized per-file totals to the shared ledger (default: dry-run, writes nothing).",
    )
    parser.add_argument(
        "--ledger-file",
        type=str,
        default=str(cu_ledger.DEFAULT_LEDGER_FILE),
        help=f"Path to the shared CU ledger. Default {cu_ledger.DEFAULT_LEDGER_FILE}.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the full machine-readable summary as JSON instead of the human-readable digest.",
    )
    args = parser.parse_args()

    search_roots = (
        [Path(p) for p in args.search_roots] if args.search_roots else list(DEFAULT_SEARCH_ROOTS)
    )

    summary = build_backfill_summary(search_roots)

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print("=" * 72)
        print(f"  CU LEDGER BACKFILL (dry-run={not args.apply}) -- month {summary['month']}")
        print("=" * 72)
        print(f"Search roots: {', '.join(summary['search_roots'])}")
        print(f"Audit files found (all paths): {summary['audit_files_found_total']}")
        print(f"Distinct by content hash: {summary['audit_files_distinct_by_content']}")
        dup_file_count = sum(len(v) for v in summary["duplicate_groups"].values())
        print(f"Duplicate copies skipped (byte-identical to a distinct file): {dup_file_count}")
        if summary["unreadable_files"]:
            print(f"Unreadable files: {len(summary['unreadable_files'])}")
            for u in summary["unreadable_files"]:
                print(f"  - {u['path']}: {u['reason']}")
        print()
        print("Month-to-date CU by key_env (summed across all DISTINCT contributing files):")
        if not summary["totals_by_key_env"]:
            print("  (no matching entries this month in any audit file found)")
        for key_env, total_cu in sorted(summary["totals_by_key_env"].items()):
            n_files = summary["files_contributing_by_key_env"][key_env]
            n_lines = summary["lines_summed_by_key_env"][key_env]
            print(f"  {key_env}: {total_cu:.0f} CU  ({n_files} distinct file(s), {n_lines} line(s) summed)")
        print()

    if args.apply:
        result = apply_backfill(summary, Path(args.ledger_file))
        print(f"[APPLY] Wrote {result['written_count']} ledger record(s) to {args.ledger_file}")
        if result["skipped_already_present"]:
            print(
                f"[APPLY] Skipped {len(result['skipped_already_present'])} (key_env, source) "
                "pair(s) already present in the ledger (idempotent re-run)."
            )
    else:
        print("[DRY-RUN] Nothing written. Re-run with --apply to write these totals to the ledger.")


if __name__ == "__main__":
    main()
