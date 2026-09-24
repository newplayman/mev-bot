"""
tools/test_rh_radar_hourly.py: Unit tests for R14-RADARHOURLY
(tools/rh_radar_hourly.py).

Zero network, zero RPC, zero dependency on production data/ contents:
- Segment/registry fixtures under tools/fixtures/rh_radar/ are genuine
  byte-exact subsets of real production files (see PROVENANCE.md there for
  source paths, sha256 sums, and the exact extraction method used); their
  expected scan_episodes() output is a recorded observation, not an
  invented expectation.
- Quoting-layer tests construct episode dicts directly as plain function
  inputs (matching the established pattern in
  tools/test_stock_arb_quote_tokens.py's use of fake 0x1111...-style pool
  addresses) and use a mock client that performs zero network I/O.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.rh_radar_hourly import (
    CU_MARGIN_PER_CANDIDATE,
    CURSOR_SCHEMA_VERSION,
    REPORT_SCHEMA_VERSION,
    find_newly_sealed_segments,
    load_cursor,
    load_resolved_pools,
    quote_new_episodes,
    run_incremental_hourly_rh_radar,
    save_cursor,
    scan_new_episodes,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "rh_radar"
FIXTURE_SEGMENT = FIXTURES_DIR / "segment_cross_pool_sample.jsonl"
FIXTURE_REGISTRY = FIXTURES_DIR / "pool_registry_slice.json"

# Real, observed golden values for FIXTURE_SEGMENT + FIXTURE_REGISTRY -- see
# tools/fixtures/rh_radar/PROVENANCE.md "Golden output" section. Not invented.
GOLDEN_EPISODE_ID = "ep-cp-70601458-1"
GOLDEN_OPEN_BLOCK = 70601458
GOLDEN_PEAK_EXCESS_BPS = 227.25
GOLDEN_IS_V4 = False


class MockRHQuoterClient:
    """Deterministic, zero-network mock standing in for AlchemyAuditClient.

    CU costs (cu_per_get_block=20, cu_per_call=26) intentionally match
    tools.alchemy_audit_client.CU_WEIGHTS exactly, so each fully-executed
    candidate costs exactly CU_MARGIN_PER_CANDIDATE (72) CU -- the same
    number tools.rh_radar_hourly.quote_new_episodes() uses to gate the
    budget, which makes CU-truncation boundaries exact/deterministic here.
    """

    def __init__(
        self,
        cu_per_get_block: int = 20,
        cu_per_call: int = 26,
        amt_in_raw: int = 100 * 10**6,
        gross_raw: int = 10 * 10**6,
        direction: int = 1,
        model_a: int = 1,
        model_b: int = 1,
    ):
        self.lane_cu_consumed = 0
        self.cu_per_get_block = cu_per_get_block
        self.cu_per_call = cu_per_call
        self.amt_in_raw = amt_in_raw
        self.gross_raw = gross_raw
        self.direction = direction
        self.model_a = model_a
        self.model_b = model_b
        self.get_block_calls = 0
        self.eth_call_calls = 0
        self.call_raw_calls = 0

    def get_block_by_number(self, b_num: int) -> Dict[str, Any]:
        self.get_block_calls += 1
        self.lane_cu_consumed += self.cu_per_get_block
        return {"hash": "0x" + format(b_num, "064x"), "baseFeePerGas": "0x10"}

    def eth_call(self, to_addr: str, data_hex: str, block_ref: Any) -> Dict[str, Any]:
        self.eth_call_calls += 1
        self.lane_cu_consumed += self.cu_per_call
        return {"ok": False}  # forces the fixed eth_price=2750.0 fallback

    def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
        self.call_raw_calls += 1
        self.lane_cu_consumed += self.cu_per_call
        raw_ret = (
            "0x"
            + hex(self.amt_in_raw)[2:].zfill(64)
            + hex(self.direction)[2:].zfill(64)
            + hex(100 * 10**18)[2:].zfill(64)
            + hex(110 * 10**6)[2:].zfill(64)
            + hex(self.gross_raw)[2:].zfill(64)
            + hex(self.model_a)[2:].zfill(64)
            + hex(self.model_b)[2:].zfill(64)
        )
        return {"ok": True, "result": raw_ret}


class RaisingClient:
    """Stand-in that fails the test if ANY method is ever called -- used to
    prove --dry-run performs zero RPC."""

    def __init__(self, *args, **kwargs):
        raise AssertionError("dry-run must never construct a client")


def _stage_fixture_run_dir(tmp_path: Path, run_name: str = "fixture-cross-pool-0001", sealed: bool = True) -> Path:
    """Copies the real fixture segment into tmp_path/raw_capture/<run_name>/segment_000001.jsonl.

    When sealed=True, backdates its mtime past the 600s "still being
    written" window so tools.stock_arb_hourly.is_segment_sealed() reports it
    sealed via the mtime path (no MANIFEST.json needed).
    """
    raw_dir = tmp_path / "raw_capture"
    run_dir = raw_dir / run_name
    run_dir.mkdir(parents=True, exist_ok=True)
    seg_path = run_dir / "segment_000001.jsonl"
    seg_path.write_text(FIXTURE_SEGMENT.read_text(encoding="utf-8"), encoding="utf-8")
    if sealed:
        old_ts = time.time() - 3700
        os.utime(seg_path, (old_ts, old_ts))
    return raw_dir


# ---------------------------------------------------------------------------
# 1. Cursor incremental: a sealed, already-processed segment is not rescanned
# ---------------------------------------------------------------------------


def test_cursor_incremental_skips_already_processed_segments(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path)

    # First pass: nothing processed yet -> the one sealed segment is new.
    empty_processed: Dict[str, Any] = {}
    first_pass = find_newly_sealed_segments(raw_dir, empty_processed)
    assert len(first_pass) == 1
    rel_path, seg_path, last_block, meta = first_pass[0]
    assert rel_path == str(Path("fixture-cross-pool-0001") / "segment_000001.jsonl")
    assert last_block == GOLDEN_OPEN_BLOCK  # highest blockNumber in the fixture

    # Simulate the cursor being updated with this segment's meta, as
    # run_incremental_hourly_rh_radar() does after a real (non-dry-run) run.
    processed = {rel_path: meta}
    cursor_path = tmp_path / "cursor.json"
    cursor = load_cursor(cursor_path)
    assert cursor["schema_version"] == CURSOR_SCHEMA_VERSION
    cursor["processed_segments"] = processed
    cursor["max_block_seen"] = last_block
    save_cursor(cursor, cursor_path)

    # Second pass: same segment must now be skipped -- it is not rescanned.
    reloaded = load_cursor(cursor_path)
    second_pass = find_newly_sealed_segments(raw_dir, reloaded["processed_segments"])
    assert second_pass == []


def test_cursor_persists_across_load_save_roundtrip(tmp_path: Path):
    cursor_path = tmp_path / "cursor.json"
    cursor = load_cursor(cursor_path)
    cursor["processed_segments"]["some/segment.jsonl"] = {"sha256": "deadbeef", "size": 123}
    cursor["max_block_seen"] = 42
    save_cursor(cursor, cursor_path)

    reloaded = load_cursor(cursor_path)
    assert reloaded["processed_segments"] == {"some/segment.jsonl": {"sha256": "deadbeef", "size": 123}}
    assert reloaded["max_block_seen"] == 42


# ---------------------------------------------------------------------------
# 2. Genuine fixture data scans to the recorded golden episode
# ---------------------------------------------------------------------------


def test_scan_new_episodes_matches_recorded_golden_output(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path)
    new_segments = find_newly_sealed_segments(raw_dir, {})
    assert len(new_segments) == 1

    episodes, raw_ticks, stale_ticks, duration_dist, pair_counts = scan_new_episodes(
        new_segments, registry_file=FIXTURE_REGISTRY, max_freshness_blocks=50
    )

    assert len(episodes) == 1
    ep = episodes[0]
    assert ep["episode_id"] == GOLDEN_EPISODE_ID
    assert ep["open_block"] == GOLDEN_OPEN_BLOCK
    assert ep["peak_excess_bps"] == GOLDEN_PEAK_EXCESS_BPS
    assert ep["is_v4"] == GOLDEN_IS_V4
    assert raw_ticks == 1
    assert stale_ticks == 0


def test_load_resolved_pools_reads_fixture_registry():
    resolved = load_resolved_pools(FIXTURE_REGISTRY)
    assert len(resolved) == 2
    for meta in resolved.values():
        assert meta["status"] == "RESOLVED"


# ---------------------------------------------------------------------------
# 3. CU-budget truncation stops exactly when the budget is filled
# ---------------------------------------------------------------------------


def _make_synthetic_episode(idx: int, peak_excess_bps: float) -> Dict[str, Any]:
    return {
        "episode_id": f"ep-synthetic-{idx}",
        "type": "CROSS_POOL",
        "pair": "WETH/SYN",
        "tokens": [USDG_ADDR, "0x9999999999999999999999999999999999999999"],
        "pool_a": f"0x{idx:040x}",
        "pool_b": f"0x{(idx + 1000):040x}",
        "is_v4": False,
        "open_block": 90000 + idx,
        "peak_excess_bps": peak_excess_bps,
    }


def test_cu_truncation_stops_when_budget_filled():
    episodes = [
        _make_synthetic_episode(1, 500.0),
        _make_synthetic_episode(2, 400.0),
        _make_synthetic_episode(3, 300.0),
        _make_synthetic_episode(4, 200.0),
        _make_synthetic_episode(5, 100.0),
    ]
    client = MockRHQuoterClient()
    cu_limit = 3 * CU_MARGIN_PER_CANDIDATE  # exactly enough for 3 candidates

    quoted, unquoted = quote_new_episodes(
        sorted_episodes=episodes,
        client=client,
        resolved_pools={},
        cu_limit=cu_limit,
    )

    assert len(quoted) == 3
    assert len(unquoted) == 2
    assert [q["episode_id"] for q in quoted] == ["ep-synthetic-1", "ep-synthetic-2", "ep-synthetic-3"]
    assert [u["episode_id"] for u in unquoted] == ["ep-synthetic-4", "ep-synthetic-5"]
    assert all(u["unquoted_reason"] == "CU_LIMIT_EXHAUSTED" for u in unquoted)
    assert client.lane_cu_consumed == cu_limit
    # 3 candidates x (1 get_block + 1 slot0 eth_call + 1 quoter call_raw)
    assert client.get_block_calls == 3
    assert client.eth_call_calls == 3
    assert client.call_raw_calls == 3


def test_cu_truncation_with_zero_budget_quotes_nothing():
    episodes = [_make_synthetic_episode(1, 500.0)]
    client = MockRHQuoterClient()
    quoted, unquoted = quote_new_episodes(
        sorted_episodes=episodes, client=client, resolved_pools={}, cu_limit=0
    )
    assert quoted == []
    assert len(unquoted) == 1
    assert client.get_block_calls == 0
    assert client.lane_cu_consumed == 0


# ---------------------------------------------------------------------------
# 4. --dry-run performs zero RPC
# ---------------------------------------------------------------------------


def test_dry_run_never_constructs_client_or_quotes(tmp_path: Path, monkeypatch):
    raw_dir = _stage_fixture_run_dir(tmp_path)
    cursor_path = tmp_path / "cursor.json"
    out_dir = tmp_path / "out"

    monkeypatch.setattr("tools.rh_radar_hourly.AlchemyAuditClient", RaisingClient)

    calls = {"n": 0}

    def _raise_execute_precision_quotes(*args, **kwargs):
        calls["n"] += 1
        raise AssertionError("dry-run must never call execute_precision_quotes")

    monkeypatch.setattr("tools.rh_radar_hourly.execute_precision_quotes", _raise_execute_precision_quotes)

    report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY,
        cursor_file=cursor_path,
        out_dir=out_dir,
        dry_run=True,
    )

    assert calls["n"] == 0
    assert report["dry_run"] is True
    assert report["cu_consumed"] == 0
    assert report["quoted_count"] == 0
    # dry-run must not advance the cursor (see run_incremental_hourly_rh_radar docstring/comment)
    assert not cursor_path.exists()


def test_dry_run_does_not_advance_cursor_but_real_run_does(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path)
    cursor_path = tmp_path / "cursor.json"

    dry_report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY,
        cursor_file=cursor_path,
        out_dir=tmp_path / "out_dry",
        dry_run=True,
    )
    assert dry_report["episodes_count"] == 1
    assert not cursor_path.exists()

    real_report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY,
        cursor_file=cursor_path,
        out_dir=tmp_path / "out_real",
        dry_run=False,
        client=MockRHQuoterClient(),
    )
    assert real_report["episodes_count"] == 1
    assert real_report["quoted_count"] == 1
    assert cursor_path.exists()

    cursor = load_cursor(cursor_path)
    assert len(cursor["processed_segments"]) == 1
    assert cursor["max_block_seen"] == GOLDEN_OPEN_BLOCK

    # A second real run against the SAME cursor now finds zero new segments.
    second_report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY,
        cursor_file=cursor_path,
        out_dir=tmp_path / "out_real2",
        dry_run=False,
        client=MockRHQuoterClient(),
    )
    assert second_report["scanned_segments_count"] == 0
    assert second_report["episodes_count"] == 0


# ---------------------------------------------------------------------------
# 5. Report field completeness (schema)
# ---------------------------------------------------------------------------

REQUIRED_REPORT_FIELDS = {
    "schema_version",
    "timestamp_utc",
    "dry_run",
    "scanned_segments_count",
    "scanned_segments",
    "episodes_count",
    "quoted_count",
    "quoted_by_evidence_level",
    "net_positive_count",
    "net_positive_sum_usdg",
    "venue_combo_breakdown",
    "v4_breakdown",
    "unquoted_count",
    "unquoted_max_excess_bps",
    "cu_consumed",
    "cu_limit",
    "evidence_level",
    "summary",
}


def test_report_schema_completeness_dry_run(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path)
    report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY,
        cursor_file=tmp_path / "cursor.json",
        out_dir=tmp_path / "out",
        dry_run=True,
    )
    missing = REQUIRED_REPORT_FIELDS - set(report.keys())
    assert not missing, f"dry-run report missing required fields: {missing}"
    assert report["schema_version"] == REPORT_SCHEMA_VERSION

    report_path = Path(report["report_path"])
    assert report_path.exists()
    with open(report_path, "r", encoding="utf-8") as f:
        written = json.load(f)
    assert written["schema_version"] == REPORT_SCHEMA_VERSION


def test_report_schema_completeness_real_run(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path)
    report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY,
        cursor_file=tmp_path / "cursor.json",
        out_dir=tmp_path / "out",
        dry_run=False,
        client=MockRHQuoterClient(),
    )
    missing = REQUIRED_REPORT_FIELDS - set(report.keys())
    assert not missing, f"real-run report missing required fields: {missing}"
    assert report["v4_breakdown"] == {"v4_episode_count": 0, "non_v4_episode_count": 1}
    assert report["quoted_count"] == 1
    assert report["cu_consumed"] == CU_MARGIN_PER_CANDIDATE
