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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR
from tools.rh_radar_hourly import (
    CU_MARGIN_PER_CANDIDATE,
    CURSOR_SCHEMA_VERSION,
    DEFAULT_MAX_EXCESS_BPS,
    DEFAULT_MIN_POOL_USD_VOLUME,
    GUARD_FORCED_CU_LIMIT,
    MONTHLY_FREE_TIER_CU,
    REPORT_SCHEMA_VERSION,
    build_execsim_arb_v4_params,
    compute_monthly_cu_guard,
    compute_naive_implausible_diagnostic,
    episode_detail_record,
    find_newly_sealed_segments,
    load_cursor,
    load_liquidity_state,
    load_resolved_pools,
    quote_new_episodes,
    resolve_base_quote_tokens,
    run_incremental_hourly_rh_radar,
    save_cursor,
    save_liquidity_state,
    scan_new_episodes,
    split_by_max_excess_bps,
    split_by_min_pool_usd_volume,
)
from tools.conftest import requires_solc

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "rh_radar"

# Pair 1: real V2 pools whose factories are NOT in config/v2_fee_table.toml.
# Used for scan-only tests (unaffected by the V2 quoting gate) and for the
# dedicated test proving that gate's real, 0-RPC UNSUPPORTED_V2_FEE_UNKNOWN
# behavior on genuine data. See PROVENANCE.md section 1-2 for why this pair
# can never reach QUOTED under the current execute_precision_quotes().
FIXTURE_SEGMENT = FIXTURES_DIR / "segment_cross_pool_sample.jsonl"
FIXTURE_REGISTRY = FIXTURES_DIR / "pool_registry_slice.json"

# Real, observed golden values for FIXTURE_SEGMENT + FIXTURE_REGISTRY -- see
# tools/fixtures/rh_radar/PROVENANCE.md "Golden output" section. Not invented.
GOLDEN_EPISODE_ID = "ep-cp-70601458-1"
GOLDEN_OPEN_BLOCK = 70601458
GOLDEN_PEAK_EXCESS_BPS = 227.25
GOLDEN_IS_V4 = False

# Pair 2: real V3 pools (skip the V2 gate entirely), used wherever a test
# needs to reach a genuine QUOTED result end to end. See PROVENANCE.md
# section 3 for provenance and the independent corroborating production
# report entry (ep-cp-70442777-14258).
FIXTURE_SEGMENT_V3 = FIXTURES_DIR / "segment_v3_cross_pool_sample.jsonl"
FIXTURE_REGISTRY_V3 = FIXTURES_DIR / "pool_registry_v3_slice.json"

GOLDEN_V3_EPISODE_ID = "ep-cp-70442777-1"
GOLDEN_V3_OPEN_BLOCK = 70442777
GOLDEN_V3_PEAK_EXCESS_BPS = 1621.88
GOLDEN_V3_IS_V4 = False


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

        # R15-TAXV34: any V3/V4 leg in the fixture episodes this mock serves now also
        # gets a real probe_storage_slot()/test_transfer_tax() call
        # (tools/r13h4_exec_sim.py) before ever reaching the roundtrip-quoter call this
        # mock otherwise always simulates below. This suite is about CU/report/checkpoint
        # plumbing, not tax behavior, so simulate a clean 0%-tax response (slot 0,
        # sent==received) for those two calls specifically, rather than letting them
        # fall through into the fixed roundtrip-quoter blob below, which would misparse
        # into a false TAX_PROBE_FAILED/UNSUPPORTED_TRANSFER_TAX and silently change what
        # this suite is testing.
        if method == "eth_call" and params:
            call_obj = params[0] if len(params) >= 1 else {}
            data_norm = str(call_obj.get("data", "")).lower()
            override = params[2] if len(params) >= 3 else None
            to_norm = str(call_obj.get("to", "")).lower()
            if data_norm.startswith("0x70a08231") and override and to_norm in override:
                state_diff = override[to_norm].get("stateDiff", {})
                addr_hex = "0x" + data_norm[-40:]
                addr_b = bytes.fromhex(addr_hex[2:].zfill(40)).rjust(32, b"\x00")
                slot_b = (0).to_bytes(32, "big")
                from Crypto.Hash import keccak as _keccak
                k = _keccak.new(digest_bits=256)
                k.update(addr_b + slot_b)
                expected_key = "0x" + k.hexdigest()
                for key, val_hex in state_diff.items():
                    if key.lower() == expected_key:
                        return {"ok": True, "result": val_hex}
                return {"ok": True, "result": "0x" + "00" * 32}
            if data_norm.startswith("0xd48dba97") and override:
                body = data_norm[10:]
                amount = int(body[128:192], 16)
                return {"ok": True, "result": "0x" + hex(amount)[2:].zfill(64) + hex(amount)[2:].zfill(64)}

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


def _stage_fixture_run_dir(
    tmp_path: Path,
    segment_source: Path = FIXTURE_SEGMENT,
    run_name: str = "fixture-cross-pool-0001",
    sealed: bool = True,
) -> Path:
    """Copies a real fixture segment into tmp_path/raw_capture/<run_name>/segment_000001.jsonl.

    When sealed=True, backdates its mtime past the 600s "still being
    written" window so tools.stock_arb_hourly.is_segment_sealed() reports it
    sealed via the mtime path (no MANIFEST.json needed).
    """
    raw_dir = tmp_path / "raw_capture"
    run_dir = raw_dir / run_name
    run_dir.mkdir(parents=True, exist_ok=True)
    seg_path = run_dir / "segment_000001.jsonl"
    seg_path.write_text(segment_source.read_text(encoding="utf-8"), encoding="utf-8")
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


@requires_solc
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

    # R15-RADARFIX: cu_reserve_safety_margin=1.0 isolates the truncation
    # MECHANISM (this test's subject) from the empirical safety-margin
    # inflation (covered separately by
    # test_cu_reserve_safety_margin_stops_earlier_than_static_floor below) --
    # with no historical samples and margin=1.0, the per-candidate reserve
    # is exactly CU_MARGIN_PER_CANDIDATE for every candidate (cold start:
    # candidate 1 uses the floor since nothing has been quoted yet;
    # candidates 2-3 use the in-run running average, which is exactly
    # CU_MARGIN_PER_CANDIDATE here since MockRHQuoterClient costs exactly
    # that per candidate) -- i.e. bit-identical to the pre-R15-RADARFIX
    # static-constant behavior this test originally asserted.
    quoted, unquoted, cu_reserve_estimate, _tax_probe_cache_stats = quote_new_episodes(
        sorted_episodes=episodes,
        client=client,
        resolved_pools={},
        cu_limit=cu_limit,
        cu_reserve_safety_margin=1.0,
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
    assert cu_reserve_estimate["source"] == "in_run_running_average"
    assert cu_reserve_estimate["reserve_cu"] == pytest.approx(CU_MARGIN_PER_CANDIDATE)


def test_cu_truncation_with_zero_budget_quotes_nothing():
    episodes = [_make_synthetic_episode(1, 500.0)]
    client = MockRHQuoterClient()
    quoted, unquoted, cu_reserve_estimate, _tax_probe_cache_stats = quote_new_episodes(
        sorted_episodes=episodes, client=client, resolved_pools={}, cu_limit=0
    )
    assert quoted == []
    assert len(unquoted) == 1
    assert client.get_block_calls == 0
    assert client.lane_cu_consumed == 0
    assert cu_reserve_estimate["source"] == "floor_only"
    assert cu_reserve_estimate["reserve_cu"] == CU_MARGIN_PER_CANDIDATE


@requires_solc
def test_cu_reserve_safety_margin_stops_earlier_than_static_floor():
    """
    R15-RADARFIX: with the DEFAULT safety margin (1.15) and no historical
    samples, the empirical in-run running average is inflated by 1.15x
    before being compared to the remaining budget -- so a budget that was
    "exactly enough for 3 candidates" under the OLD static-CU_MARGIN_PER_
    CANDIDATE-only logic (see test_cu_truncation_stops_when_budget_filled
    with margin=1.0) now stops one candidate earlier, because after
    candidate 1's real cost (exactly CU_MARGIN_PER_CANDIDATE, per
    MockRHQuoterClient) the reserve for candidate 2 becomes
    CU_MARGIN_PER_CANDIDATE * 1.15, not CU_MARGIN_PER_CANDIDATE * 1.0.
    This is the actual anti-undercount fix behavior (a): the tool now
    reserves MORE than the bare observed average, on purpose, never less.
    """
    episodes = [
        _make_synthetic_episode(1, 500.0),
        _make_synthetic_episode(2, 400.0),
        _make_synthetic_episode(3, 300.0),
    ]
    client = MockRHQuoterClient()
    cu_limit = 3 * CU_MARGIN_PER_CANDIDATE  # exactly enough for 3 under margin=1.0, NOT under 1.15

    quoted, unquoted, cu_reserve_estimate, _tax_probe_cache_stats = quote_new_episodes(
        sorted_episodes=episodes,
        client=client,
        resolved_pools={},
        cu_limit=cu_limit,
        # cu_reserve_safety_margin omitted -> DEFAULT_CU_RESERVE_SAFETY_MARGIN (1.15)
    )

    assert len(quoted) == 2
    assert len(unquoted) == 1
    assert client.lane_cu_consumed == 2 * CU_MARGIN_PER_CANDIDATE
    assert client.lane_cu_consumed <= cu_limit  # never overshoots cu_limit
    assert cu_reserve_estimate["source"] == "in_run_running_average"
    assert cu_reserve_estimate["reserve_cu"] == pytest.approx(CU_MARGIN_PER_CANDIDATE * 1.15)


# ---------------------------------------------------------------------------
# 3b. Real V2 pools with an unsupported factory correctly cost 0 CU (R14-V2
#     gate, genuine data) -- this documents WHY Pair 1 can never reach
#     QUOTED, rather than silently asserting cu_consumed == 0 to "make it
#     pass": the assertion is tied to the real status field.
# ---------------------------------------------------------------------------


@requires_solc
def test_real_run_v2_unsupported_factory_costs_zero_cu(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT)
    report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY,
        cursor_file=tmp_path / "cursor.json",
        out_dir=tmp_path / "out",
        dry_run=False,
        # R14-LIQRANK: this test is about the V2 unsupported-factory gate,
        # not liquidity ranking -- the tiny fixture segment has no recorded
        # pool volume, so min_pool_usd_volume=0.0 keeps this episode in the
        # ranking queue exactly as before that feature existed.
        min_pool_usd_volume=0.0,
        client=MockRHQuoterClient(),
    )
    assert report["episodes_count"] == 1
    assert report["quoted_count"] == 1
    # The single "quoted" record is real execute_precision_quotes() output for
    # this genuine V2xV2 episode: its factories are not in
    # config/v2_fee_table.toml, so it is excluded pre-RPC (0 CU) with status
    # UNSUPPORTED_V2_FEE_UNKNOWN -- cu_consumed==0 is a CONSEQUENCE of that
    # real status, asserted alongside it, not asserted in isolation.
    report_path = Path(report["report_path"])
    with open(report_path, "r", encoding="utf-8") as f:
        written = json.load(f)
    assert report["cu_consumed"] == 0
    assert written["quoted_by_evidence_level"].get("UNSUPPORTED_V2_FEE_UNKNOWN") == 1


# ---------------------------------------------------------------------------
# 4. --dry-run performs zero RPC
# ---------------------------------------------------------------------------


def test_dry_run_never_constructs_client_or_quotes(tmp_path: Path, monkeypatch):
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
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
        registry_file=FIXTURE_REGISTRY_V3,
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


@requires_solc
def test_dry_run_does_not_advance_cursor_but_real_run_does(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    cursor_path = tmp_path / "cursor.json"

    # R14-LIQRANK: this test is about cursor advancement, not liquidity
    # ranking -- the tiny fixture segment has no recorded pool volume, so
    # min_pool_usd_volume=0.0 on every call keeps the golden episode in the
    # ranking queue exactly as before that feature existed.
    dry_report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=cursor_path,
        out_dir=tmp_path / "out_dry",
        dry_run=True,
        min_pool_usd_volume=0.0,
    )
    assert dry_report["episodes_count"] == 1
    assert not cursor_path.exists()

    real_report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=cursor_path,
        out_dir=tmp_path / "out_real",
        dry_run=False,
        min_pool_usd_volume=0.0,
        client=MockRHQuoterClient(),
    )
    assert real_report["episodes_count"] == 1
    assert real_report["quoted_count"] == 1
    assert cursor_path.exists()

    cursor = load_cursor(cursor_path)
    assert len(cursor["processed_segments"]) == 1
    assert cursor["max_block_seen"] == GOLDEN_V3_OPEN_BLOCK

    # A second real run against the SAME cursor now finds zero new segments.
    second_report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=cursor_path,
        out_dir=tmp_path / "out_real2",
        dry_run=False,
        min_pool_usd_volume=0.0,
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
    "max_excess_bps",
    "excluded_implausible_excess_count",
    "excluded_implausible_excess_max_bps",
    "naive_diagnostic",
}


def test_report_schema_completeness_dry_run(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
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


@requires_solc
def test_report_schema_completeness_real_run(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor.json",
        out_dir=tmp_path / "out",
        dry_run=False,
        # R14-LIQRANK: this test is about report-schema completeness, not
        # liquidity ranking -- see test_real_run_v2_unsupported_factory_costs_zero_cu.
        min_pool_usd_volume=0.0,
        client=MockRHQuoterClient(),
    )
    missing = REQUIRED_REPORT_FIELDS - set(report.keys())
    assert not missing, f"real-run report missing required fields: {missing}"
    assert report["v4_breakdown"] == {"v4_episode_count": 0, "non_v4_episode_count": 1}
    assert report["quoted_count"] == 1
    # R15-TAXV34: FIXTURE_REGISTRY_V3's golden episode is a real V3-vs-V3 pool pair, so as
    # of the V3 transfer-tax probe extension it now also spends real
    # probe_storage_slot()/test_transfer_tax() calls (tools/r13h4_exec_sim.py) for both
    # legs' tokens before ever reaching the 1 roundtrip-quoter call CU_MARGIN_PER_CANDIDATE
    # (72 CU) was calibrated against alone -- previously an uncovered gap for V3 legs, not
    # exercised by this fixture at all. Value measured empirically from this exact
    # fixture/mock (not hand-derived): 228 CU (CU_MARGIN_PER_CANDIDATE's 72 + 6 additional
    # call_raw calls x cu_per_call=26 for the new tax probe).
    assert report["cu_consumed"] == 228
    # This golden episode's peak_excess_bps (1621.88) is well under the
    # default max_excess_bps (5000), so it must NOT be excluded.
    assert report["excluded_implausible_excess_count"] == 0
    assert report["max_excess_bps"] == DEFAULT_MAX_EXCESS_BPS


# ---------------------------------------------------------------------------
# 6. --max-excess-bps: implausible-excess episodes are excluded from
#    ranking/quoting, counted separately (never conflated with CU
#    truncation), and the naive (uncapped) diagnostic reports what the cap
#    prevented.
# ---------------------------------------------------------------------------


def test_split_by_max_excess_bps_partitions_correctly():
    episodes = [
        _make_synthetic_episode(1, 6000.0),
        _make_synthetic_episode(2, 5000.0),  # exactly at threshold -> plausible
        _make_synthetic_episode(3, 4000.0),
        _make_synthetic_episode(4, 100000.0),
    ]
    plausible, implausible = split_by_max_excess_bps(episodes, max_excess_bps=5000.0)
    assert [e["episode_id"] for e in plausible] == ["ep-synthetic-2", "ep-synthetic-3"]
    assert [e["episode_id"] for e in implausible] == ["ep-synthetic-1", "ep-synthetic-4"]


def test_naive_implausible_diagnostic_counts_within_naive_top_n():
    episodes = [
        _make_synthetic_episode(1, 100000.0),  # implausible, ranks #1 naively
        _make_synthetic_episode(2, 6000.0),    # implausible, ranks #2 naively
        _make_synthetic_episode(3, 300.0),     # plausible, ranks #3 naively
        _make_synthetic_episode(4, 200.0),     # plausible, ranks #4 naively (outside top 3)
    ]
    diag = compute_naive_implausible_diagnostic(episodes, naive_top_n=3, max_excess_bps=5000.0)
    assert diag["naive_top_n"] == 3
    assert diag["naive_top_n_actual_count"] == 3
    assert diag["naive_top_n_implausible_count"] == 2
    assert diag["naive_top_n_implausible_max_bps"] == 100000.0


def test_max_excess_bps_excludes_implausible_golden_episode_end_to_end(tmp_path: Path):
    """The V3 golden episode's real peak_excess_bps is 1621.88. Setting
    --max-excess-bps below that must exclude it from quoting entirely (0 CU
    consumed, since NOTHING is quoted), report it under
    excluded_implausible_excess_count/_max_bps, and the naive diagnostic
    must show it would have been the (only, therefore implausible) naive
    top-1 candidate without the cap."""
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor.json",
        out_dir=tmp_path / "out",
        dry_run=False,
        max_excess_bps=1000.0,
        client=MockRHQuoterClient(),
    )
    assert report["episodes_count"] == 1
    assert report["quoted_count"] == 0
    assert report["cu_consumed"] == 0
    assert report["excluded_implausible_excess_count"] == 1
    assert report["excluded_implausible_excess_max_bps"] == GOLDEN_V3_PEAK_EXCESS_BPS
    assert report["naive_diagnostic"]["naive_top_n_implausible_count"] == 1
    assert report["naive_diagnostic"]["naive_top_n_implausible_max_bps"] == GOLDEN_V3_PEAK_EXCESS_BPS


def test_max_excess_bps_excludes_implausible_golden_episode_dry_run(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor.json",
        out_dir=tmp_path / "out",
        dry_run=True,
        max_excess_bps=1000.0,
    )
    assert report["episodes_count"] == 1
    assert report["dry_run_would_quote_count"] == 0
    assert report["excluded_implausible_excess_count"] == 1
    assert report["excluded_implausible_excess_max_bps"] == GOLDEN_V3_PEAK_EXCESS_BPS


# ---------------------------------------------------------------------------
# 7. R14-LIQRANK: liquidity-proxy ranking guard
# ---------------------------------------------------------------------------


def test_split_by_min_pool_usd_volume_partitions_correctly():
    episodes = [
        _make_synthetic_episode(1, 500.0),  # pool_a has plenty volume
        _make_synthetic_episode(2, 400.0),  # pool_b has zero recorded volume
        _make_synthetic_episode(3, 300.0),  # both pools exactly at threshold
    ]
    liquidity_state = {
        "pool_usd_volume": {
            episodes[0]["pool_a"]: 10000.0,
            episodes[0]["pool_b"]: 5000.0,
            episodes[2]["pool_a"]: 1000.0,
            episodes[2]["pool_b"]: 1000.0,
        }
    }
    ok, filtered = split_by_min_pool_usd_volume(episodes, liquidity_state, min_pool_usd_volume=1000.0)
    assert [e["episode_id"] for e in ok] == ["ep-synthetic-1", "ep-synthetic-3"]
    assert [e["episode_id"] for e in filtered] == ["ep-synthetic-2"]  # pool_b has 0.0 < 1000.0


def test_liquidity_filter_excludes_low_volume_real_golden_episode_by_default(tmp_path: Path):
    """The real V3 golden episode's two pools each have a tiny observed
    volume in this fixture (~5.57 and ~6.12 USD -- see
    tools/test_pool_liquidity_proxy.py's golden values, computed by
    actually decoding this same fixture's Swap events), far below
    DEFAULT_MIN_POOL_USD_VOLUME (2800.61). With the default threshold left
    in place, it must be excluded as liquidity-filtered, NOT quoted, and
    NOT conflated with excluded_implausible_excess_count (its
    peak_excess_bps=1621.88 is well under DEFAULT_MAX_EXCESS_BPS)."""
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor.json",
        liquidity_state_file=tmp_path / "liquidity_state.json",
        out_dir=tmp_path / "out",
        dry_run=True,
    )
    assert report["episodes_count"] == 1
    assert report["excluded_implausible_excess_count"] == 0
    assert report["excluded_liquidity_filtered_count"] == 1
    assert report["excluded_liquidity_filtered_max_bps"] == GOLDEN_V3_PEAK_EXCESS_BPS
    assert report["dry_run_would_quote_count"] == 0
    assert report["min_pool_usd_volume"] == DEFAULT_MIN_POOL_USD_VOLUME


def test_liquidity_filter_dry_run_never_persists_state(tmp_path: Path):
    """dry-run must never write liquidity_state_file, mirroring the cursor's
    own dry-run-never-advances rule (see run_incremental_hourly_rh_radar
    docstring)."""
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    liquidity_state_path = tmp_path / "liquidity_state.json"
    run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor.json",
        liquidity_state_file=liquidity_state_path,
        out_dir=tmp_path / "out",
        dry_run=True,
    )
    assert not liquidity_state_path.exists()


@requires_solc
def test_liquidity_filter_real_run_persists_state(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    liquidity_state_path = tmp_path / "liquidity_state.json"
    run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor.json",
        liquidity_state_file=liquidity_state_path,
        out_dir=tmp_path / "out",
        dry_run=False,
        min_pool_usd_volume=0.0,  # isolate this test from the liquidity filter itself
        client=MockRHQuoterClient(),
    )
    assert liquidity_state_path.exists()
    state = load_liquidity_state(liquidity_state_path)
    assert len(state["pool_usd_volume"]) == 2  # both golden-episode pools tracked


# ---------------------------------------------------------------------------
# 8. R14-LIQRANK: persisted per-episode detail
# ---------------------------------------------------------------------------


BASE_TOKEN_ADDR = "0x" + "c" * 40


def _quoted_usdg_episode(**overrides: Any) -> Dict[str, Any]:
    """A fully-quoted, USDG-denominated CROSS_POOL episode dict shaped exactly
    like what execute_precision_quotes() (radar_full_scanner.py) leaves in
    memory after a successful QUOTED result -- used to exercise every
    R15-DETAILS field episode_detail_record() now persists."""
    ep = {
        "episode_id": "ep-x",
        "pool_a": "0xaaa",
        "pool_b": "0xbbb",
        "venue_a": "uniswap_v3",
        "venue_b": "uniswap_v4",
        "peak_excess_bps": 123.45,
        "status": "QUOTED",
        "gross_profit_usdg": 10.0,
        "net_profit_usdg": 9.5,
        "evidence_level": "V3_EXACT",
        "is_net_positive": True,
        "tokens": [USDG_ADDR, BASE_TOKEN_ADDR],
        "open_block": 123456,
        "block_hash": "0x" + "1" * 64,
        "direction": 1,
        "optimal_size_usdg": 500.0,
        "leg1_out_raw": "0x" + "2" * 64,
        "leg2_out_raw": "0x" + "3" * 64,
        # amount_in_raw = 500.0 * 10**6 (USDG, 6 decimals) -- consistent with
        # optimal_size_usdg above, matching what radar_full_scanner.py itself
        # would have computed (amt_in_raw // 10**6 == 500).
        "amount_in_raw": 500_000_000,
        "eth_price": 2750.0,
        "eth_price_source": "POOL_WETH_USDG_SLOT0_AT_BLOCK_HASH",
        "some_other_field_not_in_the_slim_schema": "ignored",
    }
    ep.update(overrides)
    return ep


def test_episode_detail_record_extracts_documented_fields():
    rec = episode_detail_record(_quoted_usdg_episode())
    assert rec == {
        "episode_id": "ep-x",
        "pool_a": "0xaaa",
        "pool_b": "0xbbb",
        "venue_a": "uniswap_v3",
        "venue_b": "uniswap_v4",
        "peak_excess_bps": 123.45,
        "status": "QUOTED",
        "gross_profit_usdg": 10.0,
        "net_profit_usdg": 9.5,
        "evidence_level": "V3_EXACT",
        "is_net_positive": True,
        "block_hash": "0x" + "1" * 64,
        "quote_block_number": 123456,
        "base_token": BASE_TOKEN_ADDR,
        "quote_token": USDG_ADDR,
        "quote_denomination": "USDG",
        "direction": 1,
        "optimal_size_usdg": 500.0,
        "leg1_out_raw": "0x" + "2" * 64,
        "leg2_out_raw": "0x" + "3" * 64,
        "amount_in_raw": 500_000_000,
        "eth_price": 2750.0,
        "eth_price_source": "POOL_WETH_USDG_SLOT0_AT_BLOCK_HASH",
    }


def test_episode_detail_record_missing_fields_are_none_not_fabricated():
    rec = episode_detail_record({"episode_id": "ep-scan-only", "pool_a": "0xaaa", "pool_b": "0xbbb"})
    assert rec["status"] is None
    assert rec["gross_profit_usdg"] is None
    assert rec["net_profit_usdg"] is None
    assert rec["evidence_level"] is None
    # R15-DETAILS additions: also None, never fabricated, for a candidate
    # that never reached the on-chain quoter.
    assert rec["block_hash"] is None
    assert rec["quote_block_number"] is None
    assert rec["base_token"] is None
    assert rec["quote_token"] is None
    assert rec["quote_denomination"] is None
    assert rec["direction"] is None
    assert rec["optimal_size_usdg"] is None
    assert rec["leg1_out_raw"] is None
    assert rec["leg2_out_raw"] is None
    assert rec["amount_in_raw"] is None
    assert rec["eth_price"] is None
    assert rec["eth_price_source"] is None


# ---------------------------------------------------------------------------
# R15-DETAILS: resolve_base_quote_tokens() and build_execsim_arb_v4_params()
# ---------------------------------------------------------------------------


def test_resolve_base_quote_tokens_prefers_usdg_over_usdc_and_weth():
    quote, base, denom = resolve_base_quote_tokens([BASE_TOKEN_ADDR, USDG_ADDR])
    assert (quote, base, denom) == (USDG_ADDR, BASE_TOKEN_ADDR, "USDG")


def test_resolve_base_quote_tokens_falls_back_to_usdc_then_weth():
    quote, base, denom = resolve_base_quote_tokens([USDC_ADDR, BASE_TOKEN_ADDR])
    assert (quote, base, denom) == (USDC_ADDR, BASE_TOKEN_ADDR, "USDC")

    quote, base, denom = resolve_base_quote_tokens([WETH_ADDR, BASE_TOKEN_ADDR])
    assert (quote, base, denom) == (WETH_ADDR, BASE_TOKEN_ADDR, "WETH")


def test_resolve_base_quote_tokens_unpriced_or_missing_returns_all_none():
    other_a = "0x" + "d" * 40
    other_b = "0x" + "e" * 40
    assert resolve_base_quote_tokens([other_a, other_b]) == (None, None, None)
    assert resolve_base_quote_tokens([]) == (None, None, None)
    assert resolve_base_quote_tokens(None) == (None, None, None)
    assert resolve_base_quote_tokens([USDG_ADDR]) == (None, None, None)


def test_build_execsim_arb_v4_params_usdg_episode_is_exactly_reconstructable():
    rec = episode_detail_record(_quoted_usdg_episode())
    params = build_execsim_arb_v4_params(rec)
    assert params["reconstructable"] is True
    assert params["reason"] is None
    assert params["pool_a"] == "0xaaa"
    assert params["pool_b"] == "0xbbb"
    assert params["token_quote"] == USDG_ADDR
    assert params["token_base"] == BASE_TOKEN_ADDR
    assert params["direction"] == 1
    assert params["block_number"] == 123456
    assert params["block_hash"] == "0x" + "1" * 64
    # amount_in_raw is present on the record -> used verbatim (priority 1),
    # not re-derived from optimal_size_usdg.
    assert params["amount_in_raw"] == 500_000_000
    assert "persisted verbatim" in params["amount_in_source"]


def test_build_execsim_arb_v4_params_weth_episode_with_amount_in_raw_is_reconstructable():
    """R15-DETAILS review follow-up: this is the exact gap the reviewer asked
    to close -- a WETH-denominated episode IS reconstructable once
    amount_in_raw is on the record, because amount_in_raw is used directly
    and never needs the lossy optimal_size_usdg/eth_price round-trip."""
    ep = _quoted_usdg_episode(tokens=[WETH_ADDR, BASE_TOKEN_ADDR], amount_in_raw=317_000_000_000_000_000)
    rec = episode_detail_record(ep)
    assert rec["quote_denomination"] == "WETH"
    assert rec["amount_in_raw"] == 317_000_000_000_000_000
    assert rec["eth_price"] == 2750.0
    assert rec["eth_price_source"] == "POOL_WETH_USDG_SLOT0_AT_BLOCK_HASH"
    params = build_execsim_arb_v4_params(rec)
    assert params["reconstructable"] is True
    assert params["reason"] is None
    assert params["token_quote"] == WETH_ADDR
    assert params["amount_in_raw"] == 317_000_000_000_000_000
    assert "persisted verbatim" in params["amount_in_source"]


def test_build_execsim_arb_v4_params_weth_episode_without_amount_in_raw_is_degenerate():
    """Legacy-report fallback: an hourly report written before this field
    existed has quote_denomination=WETH but amount_in_raw=None -- honestly
    reported as not reconstructable (reason names eth_price/WETH), never
    silently approximated."""
    ep = _quoted_usdg_episode(tokens=[WETH_ADDR, BASE_TOKEN_ADDR], amount_in_raw=None)
    rec = episode_detail_record(ep)
    assert rec["quote_denomination"] == "WETH"
    assert rec["amount_in_raw"] is None
    params = build_execsim_arb_v4_params(rec)
    assert params["reconstructable"] is False
    assert params["amount_in_raw"] is None
    assert "eth_price" in params["reason"]
    assert "WETH" in params["reason"]


def test_build_execsim_arb_v4_params_usdg_episode_without_amount_in_raw_uses_exact_fallback():
    """Legacy-report fallback for USDG/USDC: still exactly reconstructable
    from optimal_size_usdg * 10**6 even without amount_in_raw."""
    ep = _quoted_usdg_episode(amount_in_raw=None)
    rec = episode_detail_record(ep)
    assert rec["amount_in_raw"] is None
    params = build_execsim_arb_v4_params(rec)
    assert params["reconstructable"] is True
    assert params["amount_in_raw"] == 500_000_000
    assert "10**6" in params["amount_in_source"]
    assert "fallback" in params["amount_in_source"]


def test_build_execsim_arb_v4_params_non_quoted_episode_is_not_reconstructable():
    rec = episode_detail_record(
        {"episode_id": "ep-skipped", "pool_a": "0xaaa", "pool_b": "0xbbb", "status": "V4_QUOTE_UNSUPPORTED"}
    )
    params = build_execsim_arb_v4_params(rec)
    assert params["reconstructable"] is False
    assert params["amount_in_raw"] is None
    assert "V4_QUOTE_UNSUPPORTED" in params["reason"]


def test_build_execsim_arb_v4_params_quoted_but_missing_field_is_not_reconstructable():
    rec = episode_detail_record(_quoted_usdg_episode())
    rec["block_hash"] = None  # simulate a corrupt/partial record
    params = build_execsim_arb_v4_params(rec)
    assert params["reconstructable"] is False
    assert "block_hash" in params["reason"]


@requires_solc
def test_report_persists_episode_details_for_quoted_and_liquidity_filtered(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)

    # Default min_pool_usd_volume -> golden episode is liquidity-filtered.
    filtered_report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor1.json",
        liquidity_state_file=tmp_path / "liq1.json",
        out_dir=tmp_path / "out1",
        dry_run=False,
        client=MockRHQuoterClient(),
    )
    lf = filtered_report["episode_details"]["liquidity_filtered"]
    assert len(lf) == 1
    assert lf[0]["episode_id"] == GOLDEN_V3_EPISODE_ID
    assert lf[0]["peak_excess_bps"] == GOLDEN_V3_PEAK_EXCESS_BPS
    assert filtered_report["episode_details"]["quoted"] == []

    # With min_pool_usd_volume=0.0 -> it reaches quoting and its detail is
    # persisted under "quoted" with real gross/net/evidence_level fields.
    raw_dir2 = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3, run_name="fixture-run-2")
    quoted_report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir2,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor2.json",
        liquidity_state_file=tmp_path / "liq2.json",
        out_dir=tmp_path / "out2",
        dry_run=False,
        min_pool_usd_volume=0.0,
        client=MockRHQuoterClient(),
    )
    q = quoted_report["episode_details"]["quoted"]
    assert len(q) == 1
    assert q[0]["episode_id"] == GOLDEN_V3_EPISODE_ID
    assert q[0]["status"] == "QUOTED"
    assert q[0]["evidence_level"] is not None
    assert quoted_report["episode_details"]["liquidity_filtered"] == []


# ---------------------------------------------------------------------------
# 9. R14-LIQRANK: monthly CU-budget guard
# ---------------------------------------------------------------------------


def _write_audit_lines(path: Path, entries: List[Dict[str, Any]]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e) + "\n")


def test_compute_monthly_cu_guard_extrapolation_arithmetic(tmp_path: Path):
    audit_path = tmp_path / "audit.jsonl"
    _write_audit_lines(audit_path, [
        {"timestamp_utc": "2026-09-01T00:00:00+00:00", "cu_cost": 1000000},
        {"timestamp_utc": "2026-09-05T12:00:00+00:00", "cu_cost": 2000000},
        {"timestamp_utc": "2026-08-31T23:59:59+00:00", "cu_cost": 999999999},  # different month, excluded
        {"timestamp_utc": "2026-10-01T00:00:00+00:00", "cu_cost": 999999999},  # different month, excluded
    ])
    now_utc = datetime(2026, 9, 10, 0, 0, 0, tzinfo=timezone.utc)
    guard = compute_monthly_cu_guard(audit_path, now_utc, guard_pct=55.0)

    assert guard["status"] == "OK"
    assert guard["month_to_date_cu"] == pytest.approx(3000000.0)
    assert guard["days_in_month"] == 30
    assert guard["days_elapsed"] == 10
    assert guard["extrapolated_month_cu"] == pytest.approx(3000000.0 * 30 / 10)
    assert guard["threshold_cu"] == pytest.approx(0.55 * MONTHLY_FREE_TIER_CU)
    assert guard["guard_triggered"] is False  # 9,000,000 < 16,500,000


def test_compute_monthly_cu_guard_triggers_over_threshold(tmp_path: Path):
    audit_path = tmp_path / "audit.jsonl"
    _write_audit_lines(audit_path, [
        {"timestamp_utc": f"2026-09-0{i}T00:00:00+00:00", "cu_cost": 1000000} for i in range(1, 7)
    ])  # 6,000,000 month-to-date
    now_utc = datetime(2026, 9, 10, 0, 0, 0, tzinfo=timezone.utc)
    guard = compute_monthly_cu_guard(audit_path, now_utc, guard_pct=55.0)
    assert guard["extrapolated_month_cu"] == pytest.approx(6000000.0 * 3)  # 18,000,000
    assert guard["threshold_cu"] == pytest.approx(16500000.0)
    assert guard["guard_triggered"] is True


def test_compute_monthly_cu_guard_missing_file_is_unknown(tmp_path: Path):
    guard = compute_monthly_cu_guard(tmp_path / "does_not_exist.jsonl", datetime(2026, 9, 10, tzinfo=timezone.utc), 55.0)
    assert guard["status"] == "UNKNOWN"
    assert guard["guard_triggered"] is False
    assert guard["month_to_date_cu"] is None


def test_compute_monthly_cu_guard_unparseable_lines_is_unknown(tmp_path: Path):
    audit_path = tmp_path / "audit.jsonl"
    audit_path.write_text("not json at all\n{\"no_relevant_fields\": true}\n", encoding="utf-8")
    guard = compute_monthly_cu_guard(audit_path, datetime(2026, 9, 10, tzinfo=timezone.utc), 55.0)
    assert guard["status"] == "UNKNOWN"
    assert guard["guard_triggered"] is False


def test_compute_monthly_cu_guard_tolerates_some_malformed_lines(tmp_path: Path):
    audit_path = tmp_path / "audit.jsonl"
    with open(audit_path, "w", encoding="utf-8") as f:
        f.write("not json at all\n")
        f.write(json.dumps({"timestamp_utc": "2026-09-05T00:00:00+00:00", "cu_cost": 500000}) + "\n")
    guard = compute_monthly_cu_guard(audit_path, datetime(2026, 9, 10, tzinfo=timezone.utc), 55.0)
    assert guard["status"] == "OK"
    assert guard["month_to_date_cu"] == pytest.approx(500000.0)


def test_monthly_cu_guard_downgrades_cu_limit_when_over_budget(tmp_path: Path):
    audit_path = tmp_path / "audit.jsonl"
    _write_audit_lines(audit_path, [
        {"timestamp_utc": f"2026-09-0{i}T00:00:00+00:00", "cu_cost": 1000000} for i in range(1, 7)
    ])  # extrapolates to 18,000,000 > 16,500,000 threshold at 55%

    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    report = run_incremental_hourly_rh_radar(
        cu_limit=15000,  # simulates the systemd unit's higher production limit
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor.json",
        liquidity_state_file=tmp_path / "liq.json",
        out_dir=tmp_path / "out",
        dry_run=True,
        rpc_audit_file=audit_path,
        guard_now_utc=datetime(2026, 9, 10, tzinfo=timezone.utc),
    )
    assert report["monthly_cu_guard"]["status"] == "OK"
    assert report["monthly_cu_guard"]["guard_triggered"] is True
    assert report["cu_limit"] == GUARD_FORCED_CU_LIMIT


def test_monthly_cu_guard_unknown_does_not_downgrade_cu_limit(tmp_path: Path):
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    report = run_incremental_hourly_rh_radar(
        cu_limit=15000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor.json",
        liquidity_state_file=tmp_path / "liq.json",
        out_dir=tmp_path / "out",
        dry_run=True,
        rpc_audit_file=tmp_path / "does_not_exist_audit.jsonl",
        guard_now_utc=datetime(2026, 9, 10, tzinfo=timezone.utc),
    )
    assert report["monthly_cu_guard"]["status"] == "UNKNOWN"
    assert report["monthly_cu_guard"]["guard_triggered"] is False
    assert report["cu_limit"] == 15000  # NOT downgraded


# ---------------------------------------------------------------------------
# 10. R15-RADARFIX: compute_monthly_cu_guard() ledger integration
# ---------------------------------------------------------------------------


def test_compute_monthly_cu_guard_defaults_to_not_configured_without_ledger_args(tmp_path: Path):
    """Calling compute_monthly_cu_guard() without ledger_file/key_env (the
    signature every pre-R15-RADARFIX caller, including every earlier test
    in this file, uses) must reproduce the ORIGINAL single-audit-file
    result unchanged except for the three added ledger_* keys -- this is
    the documented fallback path, and it must be the DEFAULT so no existing
    caller's behavior silently changes."""
    audit_path = tmp_path / "audit.jsonl"
    _write_audit_lines(audit_path, [{"timestamp_utc": "2026-09-05T00:00:00+00:00", "cu_cost": 1000.0}])
    guard = compute_monthly_cu_guard(audit_path, datetime(2026, 9, 10, tzinfo=timezone.utc), 55.0)
    assert guard["ledger_status"] == "NOT_CONFIGURED"
    assert guard["ledger_month_to_date_cu"] is None
    assert guard["month_to_date_cu"] == pytest.approx(1000.0)


def test_compute_monthly_cu_guard_ledger_missing_falls_back_to_single_file(tmp_path: Path):
    audit_path = tmp_path / "audit.jsonl"
    _write_audit_lines(audit_path, [{"timestamp_utc": "2026-09-05T00:00:00+00:00", "cu_cost": 1000.0}])
    guard = compute_monthly_cu_guard(
        audit_path,
        datetime(2026, 9, 10, tzinfo=timezone.utc),
        55.0,
        ledger_file=tmp_path / "does_not_exist_ledger.jsonl",
        key_env="ATS_ALCHEMY_KEY1",
    )
    assert guard["ledger_status"] == "MISSING"
    assert guard["month_to_date_cu"] == pytest.approx(1000.0)  # single-file figure, unchanged


def test_compute_monthly_cu_guard_ledger_corrects_undercount_upward(tmp_path: Path):
    """The exact scenario R15-RADARFIX(b) fixes: this workspace's OWN audit
    file under-reports (it only saw 1,000 CU this month), but the shared
    ledger -- aggregating other workspaces using the SAME key -- knows
    about far more. The guard must use the LEDGER's (larger) figure, not
    silently keep trusting the single file."""
    from tools.cu_ledger import record as ledger_record

    audit_path = tmp_path / "audit.jsonl"
    _write_audit_lines(audit_path, [{"timestamp_utc": "2026-09-05T00:00:00+00:00", "cu_cost": 1000.0}])

    ledger_file = tmp_path / "cu_ledger.jsonl"
    ledger_record("ATS_ALCHEMY_KEY1", 9_000_000.0, source="other-workspace", ts=datetime(2026, 9, 5, tzinfo=timezone.utc), ledger_file=ledger_file)

    now_utc = datetime(2026, 9, 10, tzinfo=timezone.utc)
    guard = compute_monthly_cu_guard(
        audit_path, now_utc, 55.0, ledger_file=ledger_file, key_env="ATS_ALCHEMY_KEY1"
    )
    assert guard["ledger_status"] == "OK"
    assert guard["ledger_month_to_date_cu"] == pytest.approx(9_000_000.0)
    assert guard["single_file_month_to_date_cu"] == pytest.approx(1000.0)
    # max(ledger, single-file) -- the ledger, since it is larger here.
    assert guard["month_to_date_cu"] == pytest.approx(9_000_000.0)
    days_in_month = 30
    assert guard["extrapolated_month_cu"] == pytest.approx(9_000_000.0 * days_in_month / 10)


def test_compute_monthly_cu_guard_ledger_never_reports_below_single_file(tmp_path: Path):
    """The inverse case: the ledger exists but is INCOMPLETE for this
    key_env (e.g. backfill has not run yet in every workspace) and reports
    LESS than this workspace's own single audit file already knows. The
    combined figure must be max(...), never the smaller ledger figure --
    an incomplete ledger must never make the guard's month-to-date number
    go DOWN relative to what was already known."""
    from tools.cu_ledger import record as ledger_record

    audit_path = tmp_path / "audit.jsonl"
    _write_audit_lines(audit_path, [{"timestamp_utc": "2026-09-05T00:00:00+00:00", "cu_cost": 5_000_000.0}])

    ledger_file = tmp_path / "cu_ledger.jsonl"
    ledger_record("ATS_ALCHEMY_KEY1", 100.0, source="incomplete", ts=datetime(2026, 9, 5, tzinfo=timezone.utc), ledger_file=ledger_file)

    guard = compute_monthly_cu_guard(
        audit_path,
        datetime(2026, 9, 10, tzinfo=timezone.utc),
        55.0,
        ledger_file=ledger_file,
        key_env="ATS_ALCHEMY_KEY1",
    )
    assert guard["month_to_date_cu"] == pytest.approx(5_000_000.0)


@requires_solc
def test_run_incremental_hourly_real_run_records_to_ledger_when_configured(tmp_path: Path):
    """End-to-end: a real (non-dry-run) run with cu_ledger_file configured
    must (1) report cu_ledger_write_status="OK" and (2) actually leave a
    record behind that a SUBSEQUENT guard computation (e.g. next hour's
    run) can read back via month_to_date()."""
    from tools.cu_ledger import month_to_date as ledger_month_to_date

    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    ledger_file = tmp_path / "cu_ledger.jsonl"
    now_utc = datetime(2026, 9, 10, tzinfo=timezone.utc)

    report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor.json",
        out_dir=tmp_path / "out",
        dry_run=False,
        min_pool_usd_volume=0.0,
        client=MockRHQuoterClient(),
        cu_ledger_file=ledger_file,
        cu_ledger_key_env="ATS_ALCHEMY_KEY1",
        guard_now_utc=now_utc,
    )
    assert report["cu_ledger_write_status"] == "OK"
    # R15-TAXV34: same fixture/mock as test_report_schema_completeness_real_run above --
    # FIXTURE_REGISTRY_V3's golden episode is a real V3-vs-V3 pool pair, so as of the V3
    # transfer-tax probe extension it now also spends real
    # probe_storage_slot()/test_transfer_tax() calls (tools/r13h4_exec_sim.py) for both
    # legs' tokens before ever reaching the 1 roundtrip-quoter call
    # CU_MARGIN_PER_CANDIDATE (72 CU) was calibrated against alone. This test's own point
    # -- that a real run's ACTUAL cu_consumed is what gets written to and read back from
    # the ledger, not a hardcoded constant -- is unaffected: the ledger must still record
    # whatever the run really spent. Value measured empirically from this exact
    # fixture/mock (not hand-derived): 228 CU.
    assert report["cu_consumed"] == 228

    mtd = ledger_month_to_date("ATS_ALCHEMY_KEY1", now_utc=now_utc, ledger_file=ledger_file)
    assert mtd["status"] == "OK"
    assert mtd["month_to_date_cu"] == pytest.approx(228)


def test_run_incremental_hourly_dry_run_never_writes_to_ledger(tmp_path: Path):
    """Dry-run's zero-side-effect rule (see module docstring) extends to
    the ledger: it must not accumulate a write for a preview that never
    actually consumed any real CU."""
    raw_dir = _stage_fixture_run_dir(tmp_path, segment_source=FIXTURE_SEGMENT_V3)
    ledger_file = tmp_path / "cu_ledger.jsonl"

    report = run_incremental_hourly_rh_radar(
        cu_limit=10000,
        raw_dir=raw_dir,
        registry_file=FIXTURE_REGISTRY_V3,
        cursor_file=tmp_path / "cursor.json",
        out_dir=tmp_path / "out",
        dry_run=True,
        cu_ledger_file=ledger_file,
        cu_ledger_key_env="ATS_ALCHEMY_KEY1",
    )
    assert "cu_ledger_write_status" not in report
    assert not ledger_file.exists()


# ---------------------------------------------------------------------------
# 11. R15-RADARFIX(a) offline replay: the resident production defect this
#     task fixes, reproduced from REAL observed numbers and shown resolved.
# ---------------------------------------------------------------------------


def test_r15_radarfix_offline_replay_latest_round_now_stays_within_cu_limit(tmp_path: Path):
    """
    R15-RADARFIX(a) offline replay, using REAL numbers from resident
    production reports under reports/audit8/rh_radar/hourly/ (read via
    `jq -c '{cu_consumed, cu_limit, quoted_count}'` during this task's
    investigation, 2026-09-25):

      rh_radar_hourly_20260924T200953Z.json: cu_consumed=16112  cu_limit=15000 quoted_count=70   -> 230.17 CU/candidate
      rh_radar_hourly_20260924T205257Z.json: cu_consumed=14996  cu_limit=15000 quoted_count=147  -> 102.01 CU/candidate
      rh_radar_hourly_20260924T215258Z.json: cu_consumed=15668  cu_limit=15000 quoted_count=78   -> 200.87 CU/candidate
      rh_radar_hourly_20260924T225258Z.json: cu_consumed=14932  cu_limit=15000 quoted_count=111  -> 134.52 CU/candidate
      rh_radar_hourly_20260924T235256Z.json: cu_consumed=15210  cu_limit=15000 quoted_count=77   -> 197.53 CU/candidate
      rh_radar_hourly_20260925T005258Z.json: cu_consumed=15616  cu_limit=15000 quoted_count=120  -> 130.13 CU/candidate
      rh_radar_hourly_20260925T015225Z.json: cu_consumed=15358  cu_limit=15000 quoted_count=124  -> 123.85 CU/candidate
      rh_radar_hourly_20260925T025256Z.json: cu_consumed=16244  cu_limit=15000 quoted_count=165  -> 98.45  CU/candidate  <- THE OVERSHOOT this task fixes

    This test replays the failing round (cu_limit=15000) with the FIVE most
    recent PRECEDING reports as the historical lookback (lookback_n=5,
    matching DEFAULT_CU_RESERVE_LOOKBACK_REPORTS), and a mock client whose
    real per-call cost is set to that failing round's own OBSERVED average
    (16244/165 CU/candidate) for every one of up to 300 candidates offered
    (comfortably more than the 165 the old static-CU_MARGIN_PER_CANDIDATE
    logic actually quoted that round) -- proving the NEW reservation logic
    would have stopped this run at or under cu_limit=15000, where the OLD
    static-72-CU-per-candidate logic let it reach 16244.
    """
    historical_samples = [200.87, 134.52, 197.53, 130.13, 123.85]  # the 5 reports preceding the overshoot
    real_avg_cu_per_candidate = 16244.0 / 165.0  # the overshooting round's own observed average

    class ReplayClient:
        def __init__(self):
            self.lane_cu_consumed = 0.0

    episodes = [_make_synthetic_episode(i, 1000.0 - i) for i in range(300)]

    class _StubExecute:
        """Monkeypatch target: stands in for
        radar_full_scanner.execute_precision_quotes, charging exactly
        real_avg_cu_per_candidate CU per call onto client.lane_cu_consumed
        (mirroring MockRHQuoterClient's role in the other tests, but with a
        cost fixed to this specific real observed average rather than the
        3-RPC-call CU_WEIGHTS model, since that is the whole point of this
        replay: the REAL per-candidate cost this round differed from that
        model)."""

        def __init__(self, cost):
            self.cost = cost

        def __call__(self, client, sampled_candidates, resolved_pools, checkpoint_path, quoter_sol_file, tax_probe_cache=None, tax_result_ttl_seconds=None):
            client.lane_cu_consumed += self.cost
            ep = sampled_candidates[0]
            return [dict(ep, status="QUOTED", evidence_level="QUOTED")], {}

    import tools.rh_radar_hourly as rh_radar_hourly_mod

    original_execute = rh_radar_hourly_mod.execute_precision_quotes
    rh_radar_hourly_mod.execute_precision_quotes = _StubExecute(real_avg_cu_per_candidate)
    try:
        client = ReplayClient()
        quoted, unquoted, cu_reserve_estimate, _tax_probe_cache_stats = quote_new_episodes(
            sorted_episodes=episodes,
            client=client,
            resolved_pools={},
            cu_limit=15000,
            historical_cu_per_candidate_samples=historical_samples,
        )
    finally:
        rh_radar_hourly_mod.execute_precision_quotes = original_execute

    assert client.lane_cu_consumed <= 15000, (
        f"R15-RADARFIX regression: cu_consumed={client.lane_cu_consumed} exceeded cu_limit=15000 "
        f"(the exact resident defect this task fixes -- production's own last round hit "
        f"cu_consumed=16244 > cu_limit=15000 under the OLD static-CU_MARGIN_PER_CANDIDATE logic)"
    )
    # Sanity: this is a real fix, not a tautology -- some candidates WERE
    # quoted (the loop isn't simply refusing everything).
    assert len(quoted) > 0
    assert len(quoted) + len(unquoted) == len(episodes)
