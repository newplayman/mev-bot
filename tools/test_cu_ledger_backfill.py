"""
tools/test_cu_ledger_backfill.py: Unit tests for R15-RADARFIX's one-time
CU-ledger backfill script (tools/cu_ledger_backfill.py).

Zero network, zero RPC, and -- critically -- zero dependency on this
machine's real ~/Documents/ChatGPT/work/ worktree layout: every test builds
its own synthetic search_roots under tmp_path, so these tests never scan
(or depend on) whatever real audit files happen to exist on the machine
running them.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tools.cu_ledger import month_to_date
from tools.cu_ledger_backfill import (
    apply_backfill,
    build_backfill_summary,
    dedup_by_content,
    find_audit_files,
    sum_month_to_date_by_key_env,
)


def _write_audit_lines(path: Path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e) + "\n")


def _rh_key1_entry(ts_iso: str, cu_cost: float) -> dict:
    return {"timestamp_utc": ts_iso, "endpoint_alias": "alchemy-rh-key1", "cu_cost": cu_cost, "method": "eth_call"}


def _bsc_key2_entry(ts_iso: str, cu_cost: float) -> dict:
    return {"timestamp_utc": ts_iso, "endpoint_alias": "alchemy-bsc-key2", "cu_cost": cu_cost, "method": "eth_call"}


def test_find_audit_files_matches_known_filenames_only(tmp_path: Path):
    root = tmp_path / "work"
    (root / "wsA" / "reports" / "audit8").mkdir(parents=True)
    (root / "wsA" / "reports" / "audit8" / "RPC_REQUEST_AUDIT.jsonl").write_text("{}\n")
    (root / "wsB" / "reports").mkdir(parents=True)
    (root / "wsB" / "reports" / "BSC_ALCHEMY_AUDIT.jsonl").write_text("{}\n")
    (root / "wsC" / "reports").mkdir(parents=True)
    (root / "wsC" / "reports" / "SOME_OTHER_FILE.jsonl").write_text("{}\n")

    found = find_audit_files([root])
    names = sorted(p.name for p in found)
    assert names == ["BSC_ALCHEMY_AUDIT.jsonl", "RPC_REQUEST_AUDIT.jsonl"]


def test_dedup_by_content_groups_byte_identical_files(tmp_path: Path):
    a = tmp_path / "a.jsonl"
    b = tmp_path / "b.jsonl"
    c = tmp_path / "c.jsonl"
    a.write_text('{"x": 1}\n')
    b.write_text('{"x": 1}\n')  # identical to a
    c.write_text('{"x": 2}\n')  # distinct

    result = dedup_by_content([a, b, c])
    assert len(result["canonical"]) == 2
    assert result["unreadable"] == []
    # exactly one duplicate group, with one duplicate path in it
    assert sum(len(v) for v in result["duplicates"].values()) == 1


def test_sum_month_to_date_by_key_env_filters_month_and_maps_alias(tmp_path: Path):
    audit_path = tmp_path / "RPC_REQUEST_AUDIT.jsonl"
    _write_audit_lines(
        audit_path,
        [
            _rh_key1_entry("2026-09-01T00:00:00+00:00", 100.0),
            _rh_key1_entry("2026-09-15T00:00:00+00:00", 200.0),
            _rh_key1_entry("2026-08-31T23:59:59+00:00", 999999.0),  # different month
            {"timestamp_utc": "2026-09-10T00:00:00+00:00", "cu_cost": 50.0},  # missing endpoint_alias
        ],
    )
    now_utc = datetime(2026, 9, 20, tzinfo=timezone.utc)
    result = sum_month_to_date_by_key_env(audit_path, now_utc)

    assert result["readable"] is True
    assert result["per_key_env_cu"] == {"ATS_ALCHEMY_KEY1": pytest.approx(300.0)}
    assert result["per_key_env_lines"]["ATS_ALCHEMY_KEY1"] == 2
    assert result["lines_skipped"] == 1  # the missing-endpoint_alias line


def test_sum_month_to_date_unknown_alias_is_never_folded_into_known_key_env(tmp_path: Path):
    audit_path = tmp_path / "RPC_REQUEST_AUDIT.jsonl"
    _write_audit_lines(
        audit_path,
        [{"timestamp_utc": "2026-09-05T00:00:00+00:00", "endpoint_alias": "some-future-key3", "cu_cost": 77.0}],
    )
    now_utc = datetime(2026, 9, 10, tzinfo=timezone.utc)
    result = sum_month_to_date_by_key_env(audit_path, now_utc)
    assert result["per_key_env_cu"] == {"UNKNOWN_ALIAS:some-future-key3": pytest.approx(77.0)}


def test_build_backfill_summary_dedups_across_worktrees_and_sums_per_key_env(tmp_path: Path):
    """
    Reproduces the exact real-world pattern found in the investigation:
    N worktree checkouts each hold a BYTE-IDENTICAL stale snapshot of the
    same historical audit file (must be counted ONCE), plus ONE checkout
    (the "live" one) has genuinely additional lines appended beyond that
    shared snapshot (must be counted as a SEPARATE distinct file, its full
    content summed).
    """
    root = tmp_path / "work"
    shared_lines = [_rh_key1_entry("2026-09-01T00:00:00+00:00", 72.0)]

    for ws in ("ATS_STALE1_wt", "ATS_STALE2_wt", "ATS_STALE3_chk"):
        _write_audit_lines(root / ws / "reports" / "audit8" / "RPC_REQUEST_AUDIT.jsonl", shared_lines)

    # The "live" checkout: same snapshot PLUS real additional usage.
    live_lines = shared_lines + [_rh_key1_entry("2026-09-10T00:00:00+00:00", 230.0)]
    _write_audit_lines(root / "LIVE_PROD" / "reports" / "audit8" / "RPC_REQUEST_AUDIT.jsonl", live_lines)

    # A separate BSC workspace with a different key.
    _write_audit_lines(
        root / "BSC_WS" / "reports" / "audit8" / "BSC_ALCHEMY_AUDIT.jsonl",
        [_bsc_key2_entry("2026-09-05T00:00:00+00:00", 500.0)],
    )

    now_utc = datetime(2026, 9, 20, tzinfo=timezone.utc)
    summary = build_backfill_summary([root], now_utc=now_utc)

    assert summary["audit_files_found_total"] == 5
    assert summary["audit_files_distinct_by_content"] == 3  # 1 shared snapshot + 1 live + 1 bsc
    # duplicate_groups must record the 2 extra stale copies as duplicates of the canonical one
    dup_count = sum(len(v) for v in summary["duplicate_groups"].values())
    assert dup_count == 2

    # KEY1 total = 72 (the ONE counted copy of the shared snapshot) + 230 (live's extra line) = 302,
    # NOT 72*4 + 230 (which double/triple/quadruple counts the duplicated stale snapshot).
    assert summary["totals_by_key_env"]["ATS_ALCHEMY_KEY1"] == pytest.approx(302.0)
    assert summary["totals_by_key_env"]["ATS_ALCHEMY_KEY2"] == pytest.approx(500.0)


def test_apply_backfill_writes_ledger_rows_and_is_idempotent(tmp_path: Path):
    root = tmp_path / "work"
    _write_audit_lines(
        root / "wsA" / "reports" / "audit8" / "RPC_REQUEST_AUDIT.jsonl",
        [_rh_key1_entry("2026-09-01T00:00:00+00:00", 150.0)],
    )
    now_utc = datetime(2026, 9, 20, tzinfo=timezone.utc)
    summary = build_backfill_summary([root], now_utc=now_utc)

    ledger_file = tmp_path / "cu_ledger.jsonl"
    result1 = apply_backfill(summary, ledger_file)
    assert result1["written_count"] == 1
    assert result1["skipped_already_present"] == []

    mtd = month_to_date("ATS_ALCHEMY_KEY1", now_utc=now_utc, ledger_file=ledger_file)
    assert mtd["month_to_date_cu"] == pytest.approx(150.0)

    # Re-running apply_backfill with the SAME summary must not double-count.
    result2 = apply_backfill(summary, ledger_file)
    assert result2["written_count"] == 0
    assert len(result2["skipped_already_present"]) == 1

    mtd_again = month_to_date("ATS_ALCHEMY_KEY1", now_utc=now_utc, ledger_file=ledger_file)
    assert mtd_again["month_to_date_cu"] == pytest.approx(150.0)  # unchanged, not 300


def test_build_backfill_summary_empty_search_root_yields_empty_totals(tmp_path: Path):
    empty_root = tmp_path / "nothing_here"
    empty_root.mkdir()
    summary = build_backfill_summary([empty_root])
    assert summary["audit_files_found_total"] == 0
    assert summary["totals_by_key_env"] == {}
