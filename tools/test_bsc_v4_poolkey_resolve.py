"""Zero-network unit tests for tools/bsc_v4_poolkey_resolve.py.

`get_logs_fn` is always a plain Python callable stub in these tests -- no
socket is ever opened. PublicnodeClient itself (the only class doing real
I/O) is not instantiated here.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any, Dict, List

from tools.bsc_v4_poolkey_resolve import (
    INITIALIZE_TOPIC0,
    V4_SWAP_EVENT_SIG_TOPIC0,
    ArchiveRequiredError,
    backward_gallop_windows,
    compute_pool_id,
    decode_initialize_log,
    encode_pool_key,
    estimate_full_scan,
    resolve_pool_ids,
    scan_v4_pool_ids,
    verify_pool_key,
)


def _write_sealed_segment(path: Path, records: list[dict]) -> None:
    with gzip.open(path, "wt") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


def test_scan_v4_pool_ids_tracks_earliest_block(tmp_path: Path) -> None:
    seg = tmp_path / "seg.jsonl.gz.sealed"
    pid = "0x" + "ab" * 32
    _write_sealed_segment(
        seg,
        [
            {"topics": [V4_SWAP_EVENT_SIG_TOPIC0, pid], "blockNumber": "0x10"},
            {"topics": [V4_SWAP_EVENT_SIG_TOPIC0, pid], "blockNumber": "0x5"},
            {"topics": [V4_SWAP_EVENT_SIG_TOPIC0, pid], "blockNumber": "0x20"},
            {"topics": ["0xother"], "blockNumber": "0x1"},
        ],
    )
    result = scan_v4_pool_ids([seg])
    assert result == {pid: 5}


def test_scan_v4_pool_ids_ignores_records_without_block(tmp_path: Path) -> None:
    seg = tmp_path / "seg.jsonl.gz.sealed"
    pid = "0x" + "cd" * 32
    _write_sealed_segment(seg, [{"topics": [V4_SWAP_EVENT_SIG_TOPIC0, pid]}])
    assert scan_v4_pool_ids([seg]) == {}


def test_pool_id_roundtrip_compute_and_verify() -> None:
    c0 = "0x" + "11" * 20
    c1 = "0x" + "22" * 20
    fee = 3000
    tick_spacing = 60
    hooks = "0x" + "00" * 20
    pool_id = compute_pool_id(c0, c1, fee, tick_spacing, hooks)
    key = {"pool_id": pool_id, "currency0": c0, "currency1": c1, "fee": fee, "tickSpacing": tick_spacing, "hooks": hooks}
    assert verify_pool_key(key) is True


def test_verify_pool_key_rejects_tampered_fee() -> None:
    c0 = "0x" + "11" * 20
    c1 = "0x" + "22" * 20
    hooks = "0x" + "00" * 20
    pool_id = compute_pool_id(c0, c1, 3000, 60, hooks)
    tampered = {"pool_id": pool_id, "currency0": c0, "currency1": c1, "fee": 500, "tickSpacing": 60, "hooks": hooks}
    assert verify_pool_key(tampered) is False


def _build_initialize_log(currency0: str, currency1: str, fee: int, tick_spacing: int, hooks: str, sqrt_price: int, tick: int):
    pool_id = compute_pool_id(currency0, currency1, fee, tick_spacing, hooks)
    topics = [
        INITIALIZE_TOPIC0,
        pool_id,
        "0x" + "0" * 24 + currency0[2:],
        "0x" + "0" * 24 + currency1[2:],
    ]

    def word(i: int, signed: bool = False) -> str:
        if signed and i < 0:
            i = (1 << 256) + i
        return "%064x" % i

    hooks_word = "0" * 24 + hooks[2:]
    data = word(fee) + word(tick_spacing, signed=True) + hooks_word + word(sqrt_price) + word(tick, signed=True)
    return pool_id, topics, "0x" + data


def test_decode_initialize_log_matches_compute_pool_id() -> None:
    c0, c1, hooks = "0x" + "11" * 20, "0x" + "22" * 20, "0x" + "00" * 20
    pool_id, topics, data = _build_initialize_log(c0, c1, 500, 10, hooks, 79228162514264337593543950336, -100)
    decoded = decode_initialize_log(topics, data)
    assert decoded is not None
    assert decoded["pool_id"] == pool_id
    assert decoded["fee"] == 500
    assert decoded["tickSpacing"] == 10
    assert decoded["hooks"] == hooks
    assert decoded["tick_at_init"] == -100
    assert verify_pool_key(decoded) is True


def test_decode_initialize_log_wrong_topic0_returns_none() -> None:
    assert decode_initialize_log(["0xnotinit", "0x00", "0x00", "0x00"], "0x" + "00" * 160) is None


def test_decode_initialize_log_short_topics_returns_none() -> None:
    assert decode_initialize_log([INITIALIZE_TOPIC0, "0x00"], "0x" + "00" * 160) is None


def test_backward_gallop_windows_covers_backward_and_stops_at_zero() -> None:
    windows = backward_gallop_windows(anchor_block=12000, window=5000, max_windows=8)
    # first window ends at anchor, starts 5000 blocks back
    assert windows[0] == (7001, 12000)
    # windows must be monotonically decreasing and non-overlapping
    for (f1, t1), (f2, t2) in zip(windows, windows[1:]):
        assert f2 == t1 - 5000 + 1 or f2 == 0  # doubling growth or clamp
        assert t2 < f1
    # never goes below block 0
    assert all(f >= 0 for f, _ in windows)


def test_backward_gallop_windows_stops_early_near_genesis() -> None:
    windows = backward_gallop_windows(anchor_block=100, window=5000, max_windows=8)
    assert windows[0] == (0, 100)
    assert len(windows) == 1  # from_block hit 0 immediately, no further hops


def test_resolve_pool_ids_finds_in_first_window() -> None:
    c0, c1, hooks = "0x" + "11" * 20, "0x" + "22" * 20, "0x" + "00" * 20
    pool_id, topics, data = _build_initialize_log(c0, c1, 3000, 60, hooks, 1, 0)
    log = {"topics": topics, "data": data}

    def fake_get_logs(address: str, filt_topics: List[Any], from_block: int, to_block: int) -> List[Dict[str, Any]]:
        return [log]

    outcome = resolve_pool_ids("0xPoolManager", {pool_id: 10000}, fake_get_logs, window=5000, max_windows=8)
    assert pool_id in outcome.resolved
    assert outcome.resolved[pool_id]["fee"] == 3000
    assert outcome.calls_used_per_pool[pool_id] == 1
    assert outcome.total_calls_used == 1
    assert outcome.unresolved == []


def test_resolve_pool_ids_reports_unresolved_when_never_found() -> None:
    def fake_get_logs(address: str, filt_topics: List[Any], from_block: int, to_block: int) -> List[Dict[str, Any]]:
        return []

    # anchor_block chosen large enough that 3 doubling hops (5000, 10000,
    # 20000 blocks) never clamp to block 0, so all 3 windows are consumed.
    outcome = resolve_pool_ids("0xPoolManager", {"0xmissing": 10_000_000}, fake_get_logs, window=5000, max_windows=3)
    assert outcome.resolved == {}
    assert outcome.unresolved == ["0xmissing"]
    assert outcome.calls_used_per_pool["0xmissing"] == 3  # exhausted all 3 windows


def test_resolve_pool_ids_discards_log_that_fails_verification() -> None:
    # A log whose decoded fields don't hash back to the requested pool_id
    # must NOT be accepted as a resolution (guards against topic collisions
    # or malformed data).
    c0, c1, hooks = "0x" + "11" * 20, "0x" + "22" * 20, "0x" + "00" * 20
    real_pool_id, topics, data = _build_initialize_log(c0, c1, 3000, 60, hooks, 1, 0)
    bogus_target_pool_id = "0x" + "ff" * 32
    log = {"topics": topics, "data": data}  # decodes to real_pool_id, not bogus_target_pool_id

    def fake_get_logs(address: str, filt_topics: List[Any], from_block: int, to_block: int) -> List[Dict[str, Any]]:
        return [log]

    outcome = resolve_pool_ids("0xPoolManager", {bogus_target_pool_id: 10000}, fake_get_logs, window=5000, max_windows=2)
    assert bogus_target_pool_id not in outcome.resolved
    assert bogus_target_pool_id in outcome.unresolved


def test_resolve_pool_ids_stops_backward_walk_on_archive_required() -> None:
    # publicnode's anonymous tier rejects getLogs beyond its non-archive
    # retention window with HTTP 403 "Archive requests require a personal
    # token" (observed 2026-09-25 against the real endpoint). Once that
    # error fires on one window, every remaining (older) window would hit
    # the same wall, so resolve_pool_ids must stop immediately for that
    # pool_id instead of burning the rest of its window budget.
    call_log: List[Any] = []

    def fake_get_logs(address: str, filt_topics: List[Any], from_block: int, to_block: int) -> List[Dict[str, Any]]:
        call_log.append((from_block, to_block))
        raise ArchiveRequiredError("archive required for this range")

    outcome = resolve_pool_ids("0xPoolManager", {"0xdeep": 20_000_000}, fake_get_logs, window=5000, max_windows=8)
    assert outcome.resolved == {}
    assert outcome.unresolved == ["0xdeep"]
    assert len(call_log) == 1  # stopped after the first archive-blocked window
    assert outcome.calls_used_per_pool["0xdeep"] == 1
    assert outcome.unresolved_reasons["0xdeep"].startswith("archive_required")


def test_resolve_pool_ids_recovers_after_archive_error_on_other_pool() -> None:
    # One pool being archive-blocked must not affect a later pool that
    # resolves normally in its own first window.
    c0, c1, hooks = "0x" + "11" * 20, "0x" + "22" * 20, "0x" + "00" * 20
    pool_id_ok, topics, data = _build_initialize_log(c0, c1, 3000, 60, hooks, 1, 0)
    log = {"topics": topics, "data": data}

    def fake_get_logs(address: str, filt_topics: List[Any], from_block: int, to_block: int) -> List[Dict[str, Any]]:
        target = filt_topics[1]
        if target == "0xdeep":
            raise ArchiveRequiredError("archive required")
        return [log]

    outcome = resolve_pool_ids(
        "0xPoolManager", {"0xdeep": 20_000_000, pool_id_ok: 20_000_000}, fake_get_logs, window=5000, max_windows=8
    )
    assert "0xdeep" in outcome.unresolved
    assert pool_id_ok in outcome.resolved


def test_estimate_full_scan_is_purely_computed() -> None:
    est = estimate_full_scan(n_targets=1358, avg_calls_per_resolved=2.0, resolution_rate=0.5, rate_limit_per_sec=0.05)
    assert est["degenerate"] is False
    assert est["estimated_total_calls"] == 1358 * 2.0
    assert est["estimated_seconds"] == (1358 * 2.0) / 0.05
    assert est["estimated_resolved_count"] == 1358 * 0.5
    assert f"{1358 * 2.0:.0f}" in est["note"]


def test_estimate_full_scan_degenerate_on_zero_rate() -> None:
    est = estimate_full_scan(n_targets=10, avg_calls_per_resolved=1.0, resolution_rate=1.0, rate_limit_per_sec=0.0)
    assert est["degenerate"] is True
