"""
tools/test_cu_ledger.py: Unit tests for R15-RADARFIX's shared
cross-workspace CU ledger (tools/cu_ledger.py).

Zero network, zero RPC. Every test uses an explicit tmp_path ledger_file --
never the real default (~/.local/state/ats/cu_ledger.jsonl) -- so these
tests can never be affected by, or pollute, whatever the real shared
ledger on the machine running them currently contains.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tools.cu_ledger import record, month_to_date


def test_record_appends_one_line_with_expected_fields(tmp_path: Path):
    ledger_file = tmp_path / "cu_ledger.jsonl"
    ts = datetime(2026, 9, 10, 12, 0, 0, tzinfo=timezone.utc)

    entry = record("ATS_ALCHEMY_KEY1", 1234.5, source="unit-test", ts=ts, ledger_file=ledger_file)

    assert ledger_file.is_file()
    lines = ledger_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    written = json.loads(lines[0])
    assert written["key_env"] == "ATS_ALCHEMY_KEY1"
    assert written["cu"] == 1234.5
    assert written["source"] == "unit-test"
    assert written["ts"] == ts.isoformat()
    assert "recorded_at_utc" in written
    assert entry == written


def test_record_never_stores_a_key_value_field(tmp_path: Path):
    """Anti-fabrication / secrecy discipline: the ledger record schema has
    no field that could hold an actual API key value -- key_env is always
    the environment-variable NAME."""
    ledger_file = tmp_path / "cu_ledger.jsonl"
    entry = record("ATS_ALCHEMY_KEY1", 10.0, source="unit-test", ledger_file=ledger_file)
    assert "key" not in entry
    assert "api_key" not in entry
    assert "value" not in entry


def test_month_to_date_missing_ledger_file_is_missing_status(tmp_path: Path):
    result = month_to_date("ATS_ALCHEMY_KEY1", ledger_file=tmp_path / "does_not_exist.jsonl")
    assert result["status"] == "MISSING"
    assert result["month_to_date_cu"] is None


def test_month_to_date_sums_only_matching_key_env_and_month(tmp_path: Path):
    ledger_file = tmp_path / "cu_ledger.jsonl"
    now_utc = datetime(2026, 9, 15, tzinfo=timezone.utc)

    record("ATS_ALCHEMY_KEY1", 1000.0, source="fileA", ts=datetime(2026, 9, 1, tzinfo=timezone.utc), ledger_file=ledger_file)
    record("ATS_ALCHEMY_KEY1", 2000.0, source="fileB", ts=datetime(2026, 9, 20, tzinfo=timezone.utc), ledger_file=ledger_file)
    # Different key_env -- must not be summed into KEY1's total.
    record("ATS_ALCHEMY_KEY2", 5000.0, source="fileC", ts=datetime(2026, 9, 10, tzinfo=timezone.utc), ledger_file=ledger_file)
    # Different month -- must not be summed into September's total.
    record("ATS_ALCHEMY_KEY1", 999999.0, source="fileD", ts=datetime(2026, 8, 31, tzinfo=timezone.utc), ledger_file=ledger_file)
    record("ATS_ALCHEMY_KEY1", 999999.0, source="fileE", ts=datetime(2026, 10, 1, tzinfo=timezone.utc), ledger_file=ledger_file)

    result = month_to_date("ATS_ALCHEMY_KEY1", now_utc=now_utc, ledger_file=ledger_file)
    assert result["status"] == "OK"
    assert result["month_to_date_cu"] == pytest.approx(3000.0)
    assert result["lines_matched"] == 2

    result_key2 = month_to_date("ATS_ALCHEMY_KEY2", now_utc=now_utc, ledger_file=ledger_file)
    assert result_key2["month_to_date_cu"] == pytest.approx(5000.0)


def test_month_to_date_present_but_empty_for_key_is_ok_zero_not_missing(tmp_path: Path):
    """A ledger that EXISTS but has no entries for this key_env this month
    is status OK with month_to_date_cu=0.0 -- distinct from a MISSING
    ledger file (None). These are different facts and must not be
    conflated (see module docstring)."""
    ledger_file = tmp_path / "cu_ledger.jsonl"
    record("ATS_ALCHEMY_KEY2", 100.0, source="other-key", ledger_file=ledger_file)

    result = month_to_date("ATS_ALCHEMY_KEY1", ledger_file=ledger_file)
    assert result["status"] == "OK"
    assert result["month_to_date_cu"] == 0.0


def test_month_to_date_tolerates_malformed_lines(tmp_path: Path):
    ledger_file = tmp_path / "cu_ledger.jsonl"
    with open(ledger_file, "w", encoding="utf-8") as f:
        f.write("not json at all\n")
        f.write(json.dumps({"key_env": "ATS_ALCHEMY_KEY1"}) + "\n")  # missing cu/ts
        f.write(
            json.dumps(
                {
                    "key_env": "ATS_ALCHEMY_KEY1",
                    "cu": 42.0,
                    "ts": datetime(2026, 9, 5, tzinfo=timezone.utc).isoformat(),
                }
            )
            + "\n"
        )

    result = month_to_date(
        "ATS_ALCHEMY_KEY1", now_utc=datetime(2026, 9, 10, tzinfo=timezone.utc), ledger_file=ledger_file
    )
    assert result["status"] == "OK"
    assert result["month_to_date_cu"] == pytest.approx(42.0)


def test_record_concurrent_appends_all_survive(tmp_path: Path):
    """Guards the flock discipline: many sequential record() calls (a
    stand-in for concurrent writers, since this test process is itself
    single-threaded -- the flock is exercised on every call regardless)
    must all land as distinct, unbroken JSON lines, never interleaved or
    truncated."""
    ledger_file = tmp_path / "cu_ledger.jsonl"
    for i in range(50):
        record("ATS_ALCHEMY_KEY1", float(i), source=f"writer-{i}", ledger_file=ledger_file)

    lines = ledger_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 50
    for line in lines:
        rec = json.loads(line)  # raises if any line is malformed/interleaved
        assert rec["key_env"] == "ATS_ALCHEMY_KEY1"

    result = month_to_date("ATS_ALCHEMY_KEY1", ledger_file=ledger_file)
    assert result["month_to_date_cu"] == pytest.approx(sum(range(50)))
