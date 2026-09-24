#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_liqscan.py: Zero-network coverage for R14-LIQSCAN's low-liquidity
exclusion filter (tools/radar_full_scanner.py's filter_low_liquidity_episodes()).

Background: R14-LIQRANK's threshold trade-off table (computed by decoding real
raw_capture Swap-event amounts for the pools referenced by T3000's 422 net-positive
episodes, the V4CAP tail's 1,976 already-quoted garbage episodes, and a reproduced
top-167 cold-start candidate set) showed peak_excess_bps-only ranking/sampling lets
starved/near-dead V4 pools crowd out real opportunity. filter_low_liquidity_episodes()
removes episodes whose weaker pool leg's USD-volume proxy falls below
min_pool_usd_volume from the sampling population BEFORE stratified_sample_neyman ever
sees it -- mirroring filter_implausible_excess_episodes()'s own R14-EXCAP pattern
(same test file structure as tools/test_v2_excess_cap.py, which covers that sibling
filter).

Covers:
1. Exclusion count, excluded-distribution (p10/p50/max), and venue-combo-top5 are
   computed correctly against a hand-picked, hand-computed episode set with a
   synthetic liquidity_state.
2. The exclusion genuinely happens BEFORE stratified sampling: an excluded episode_id
   never appears in stratified_sample_neyman's output, even when the tail stratum is
   sized large enough that it would otherwise have room for it.
3. min_pool_usd_volume is folded into the sampling fingerprint as a top-level field
   (it changes the sampling population, exactly like max_excess_bps): a resume with a
   different min_pool_usd_volume, or against a fingerprint that never had the field at
   all (a genuinely pre-R14-LIQSCAN checkpoint), is refused.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from tools.radar_full_scanner import (
    MIN_POOL_USD_VOLUME_DEFAULT,
    ResumeMismatchError,
    compute_sampling_fingerprint,
    filter_low_liquidity_episodes,
    stratified_sample_neyman,
    validate_resume_consistency,
    write_sampling_meta,
)


def _episode(ep_id: str, peak_excess_bps: float, venue_a: str, venue_b: str, pool_a: str, pool_b: str):
    return {
        "episode_id": ep_id,
        "peak_excess_bps": peak_excess_bps,
        "venue_a": venue_a,
        "venue_b": venue_b,
        "pool_a": pool_a,
        "pool_b": pool_b,
    }


def _liquidity_state(pool_volumes: dict):
    """Minimal synthetic liquidity_state -- same shape
    tools.pool_liquidity_proxy.new_state()/load_state() produce."""
    return {"pool_usd_volume": dict(pool_volumes)}


# ---------------------------------------------------------------------------
# 1. filter_low_liquidity_episodes: exclusion count, distribution, venue top5.
# ---------------------------------------------------------------------------


def test_filter_low_liquidity_episodes_hand_computed():
    episodes = [
        _episode("e1", 100.0, "uniswap_v3", "uniswap_v3", "0xaaa", "0xbbb"),   # both liquid -> kept
        _episode("e2", 60000.0, "v4_a", "v4_b", "0xv4a1", "0xv4b1"),           # v4b1 has 0 volume -> excluded
        _episode("e3", 70000.0, "v4_a", "v4_b", "0xv4a2", "0xv4b1"),           # shares low pool -> excluded
        _episode("e4", 80000.0, "v4_c", "v4_d", "0xv4c1", "0xv4d1"),           # both below threshold -> excluded
        _episode("e5", 200.0, "uniswap_v3", "uniswap_v3", "0xaaa", "0xccc"),   # both liquid -> kept
    ]
    liquidity_state = _liquidity_state({
        "0xaaa": 10000.0,
        "0xbbb": 5000.0,
        "0xccc": 8000.0,
        "0xv4a1": 10000.0,
        # "0xv4b1" deliberately absent -> defaults to 0.0
        "0xv4a2": 10000.0,
        "0xv4c1": 50.0,
        "0xv4d1": 50.0,
    })

    kept, report = filter_low_liquidity_episodes(episodes, liquidity_state, min_pool_usd_volume=1000.0)

    assert [ep["episode_id"] for ep in kept] == ["e1", "e5"]
    assert report["min_pool_usd_volume"] == 1000.0
    assert report["total_before_exclusion"] == 5
    assert report["total_after_exclusion"] == 2
    assert report["excluded_low_liquidity_count"] == 3

    dist = report["excluded_peak_excess_bps_distribution"]
    # excluded peak_excess_bps sorted: [60000, 70000, 80000] -- identical shape to
    # test_v2_excess_cap.py's own hand-computed p10/p50/max for the same 3 values.
    assert dist == {"count": 3, "p10": 62000.0, "p50": 70000.0, "max": 80000.0}

    assert report["excluded_venue_combo_top5"] == [
        {"venue_a": "v4_a", "venue_b": "v4_b", "count": 2},
        {"venue_a": "v4_c", "venue_b": "v4_d", "count": 1},
    ]


def test_filter_low_liquidity_episodes_none_excluded_is_degenerate():
    episodes = [_episode("e1", 100.0, "uniswap_v3", "uniswap_v3", "0xaaa", "0xbbb")]
    liquidity_state = _liquidity_state({"0xaaa": 10000.0, "0xbbb": 10000.0})
    kept, report = filter_low_liquidity_episodes(
        episodes, liquidity_state, min_pool_usd_volume=MIN_POOL_USD_VOLUME_DEFAULT
    )
    assert kept == episodes
    assert report["excluded_low_liquidity_count"] == 0
    assert report["total_before_exclusion"] == report["total_after_exclusion"] == 1
    # DEGENERATE: no excluded samples, distribution must be all-None, not a fabricated 0.
    assert report["excluded_peak_excess_bps_distribution"] == {"count": 0, "p10": None, "p50": None, "max": None}
    assert report["excluded_venue_combo_top5"] == []


def test_filter_low_liquidity_episodes_unknown_pool_defaults_to_zero_not_error():
    """A pool absent from liquidity_state (never observed in raw_capture, or a
    lookup-key mismatch) must be treated as 0.0 USD volume -- excluded, not an
    exception and not silently assumed liquid."""
    episodes = [_episode("e1", 100.0, "v", "v", "0xunseen1", "0xunseen2")]
    kept, report = filter_low_liquidity_episodes(episodes, _liquidity_state({}), min_pool_usd_volume=1.0)
    assert kept == []
    assert report["excluded_low_liquidity_count"] == 1


# ---------------------------------------------------------------------------
# 2. The exclusion happens BEFORE stratified sampling: an excluded episode_id must
#    never reach stratified_sample_neyman's output, even with a tail large enough to
#    have otherwise included it.
# ---------------------------------------------------------------------------


def test_excluded_episodes_never_reach_stratified_sampling():
    episodes = [
        _episode("keep-1", 100.0, "uniswap_v3", "uniswap_v3", "0xaaa", "0xbbb"),
        _episode("keep-2", 200.0, "uniswap_v3", "uniswap_v3", "0xaaa", "0xccc"),
        _episode("garbage-1", 60000.0, "v4_a", "v4_b", "0xv4a1", "0xv4b1"),
        _episode("garbage-2", 70000.0, "v4_a", "v4_b", "0xv4a2", "0xv4b1"),
        _episode("garbage-3", 80000.0, "v4_c", "v4_d", "0xv4c1", "0xv4d1"),
    ]
    liquidity_state = _liquidity_state({
        "0xaaa": 10000.0, "0xbbb": 5000.0, "0xccc": 8000.0,
        "0xv4a1": 10000.0, "0xv4a2": 10000.0, "0xv4c1": 50.0, "0xv4d1": 50.0,
        # "0xv4b1" absent -> 0.0
    })

    kept, report = filter_low_liquidity_episodes(episodes, liquidity_state, min_pool_usd_volume=1000.0)
    assert report["excluded_low_liquidity_count"] == 3

    # tail_count=10 comfortably exceeds len(kept)=2, so if the garbage episodes had NOT
    # been filtered out first, they would have landed in the tail stratum (they have the
    # highest peak_excess_bps by far) instead of being absent entirely.
    sampled_episodes, strata_meta = stratified_sample_neyman(
        kept, tail_count=10, body_strata_count=1, samples_per_stratum=1, random_seed=42,
    )

    sampled_ids = {ep["episode_id"] for ep in sampled_episodes}
    assert sampled_ids == {"keep-1", "keep-2"}
    assert "garbage-1" not in sampled_ids
    assert "garbage-2" not in sampled_ids
    assert "garbage-3" not in sampled_ids

    tail_stratum = next(sm for sm in strata_meta if sm["stratum"] == "tail")
    assert tail_stratum["total_episodes_N_i"] == 2  # the POST-exclusion population, not 5
    assert tail_stratum["stratum_name"] == "Tail (Top 2 Peak Excess)"


def test_liquidity_filter_applied_after_excess_filter_both_before_sampling():
    """End-to-end ordering check mirroring run_full_radar()'s own step 5b -> 5c -> 6
    sequence: an episode excluded by max_excess_bps never even reaches the liquidity
    filter's accounting, and an episode that survives the excess cap but fails the
    liquidity floor is excluded separately -- the two counts never overlap or hide
    each other."""
    from tools.radar_full_scanner import filter_implausible_excess_episodes

    episodes = [
        _episode("keep", 100.0, "uniswap_v3", "uniswap_v3", "0xaaa", "0xbbb"),
        _episode("excess-garbage", 999999.0, "v4_a", "v4_b", "0xhigh1", "0xhigh2"),
        _episode("illiquid", 300.0, "v4_c", "v4_d", "0xlow1", "0xlow2"),
    ]
    liquidity_state = _liquidity_state({
        "0xaaa": 10000.0, "0xbbb": 10000.0,
        "0xhigh1": 10000.0, "0xhigh2": 10000.0,  # plenty liquid, but excluded by excess cap first
        "0xlow1": 5.0, "0xlow2": 5.0,
    })

    after_excess, excess_report = filter_implausible_excess_episodes(episodes, max_excess_bps=50000.0)
    assert [e["episode_id"] for e in after_excess] == ["keep", "illiquid"]
    assert excess_report["excluded_implausible_excess_count"] == 1

    after_liquidity, liq_report = filter_low_liquidity_episodes(
        after_excess, liquidity_state, min_pool_usd_volume=1000.0
    )
    assert [e["episode_id"] for e in after_liquidity] == ["keep"]
    assert liq_report["excluded_low_liquidity_count"] == 1
    assert liq_report["total_before_exclusion"] == 2  # post-excess-filter population, not 3


# ---------------------------------------------------------------------------
# 3. min_pool_usd_volume resume-fingerprint guard.
# ---------------------------------------------------------------------------


def _fp(min_pool_usd_volume):
    return compute_sampling_fingerprint(
        [{"episode_id": "a"}],
        tail_count=1,
        body_strata_count=0,
        samples_per_stratum=0,
        random_seed=42,
        max_freshness_blocks=50,
        min_pool_usd_volume=min_pool_usd_volume,
    )


def test_identical_min_pool_usd_volume_resumes_fine():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(1000.0))
        validate_resume_consistency(ck, _fp(1000.0))  # must not raise


def test_differing_min_pool_usd_volume_refuses_resume():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(1000.0))
        with pytest.raises(ResumeMismatchError, match="min_pool_usd_volume"):
            validate_resume_consistency(ck, _fp(2800.61))


def test_partial_missing_min_pool_usd_volume_field_entirely_refuses_resume():
    """Simulates a genuinely pre-R14-LIQSCAN checkpoint whose fingerprint never had a
    "min_pool_usd_volume" key at all (None, from before this parameter existed)."""
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        old_meta = compute_sampling_fingerprint(
            [{"episode_id": "a"}],
            tail_count=1,
            body_strata_count=0,
            samples_per_stratum=0,
            random_seed=42,
            max_freshness_blocks=50,
            # min_pool_usd_volume omitted entirely -> defaults to None inside the fingerprint.
        )
        write_sampling_meta(ck, old_meta)
        with pytest.raises(ResumeMismatchError, match="min_pool_usd_volume"):
            validate_resume_consistency(ck, _fp(MIN_POOL_USD_VOLUME_DEFAULT))


# ---------------------------------------------------------------------------
# 4. compute_liquidity_state_for_scan(): one-shot, zero-dependency-on-resident-state
#    computation, with optional --liquidity-state reuse.
# ---------------------------------------------------------------------------


def test_compute_liquidity_state_for_scan_without_state_file(tmp_path: Path, monkeypatch):
    """Without a liquidity_state_file, computation starts fresh and nothing is
    persisted anywhere."""
    from tools import radar_full_scanner as rfs

    calls = {"applied": []}

    def fake_enumerate(raw_dir):
        return ["seg_a.jsonl", "seg_b.jsonl"]

    def fake_apply(segment_files, resolved_pools, state):
        calls["applied"].append(list(segment_files))
        state["pool_usd_volume"]["0xaaa"] = 42.0
        return {"files_applied": 2, "files_already_processed": 0, "swap_volume_updates": 5, "eth_price_last": None}

    monkeypatch.setattr("tools.pool_liquidity_proxy.enumerate_all_segment_files", fake_enumerate)
    monkeypatch.setattr("tools.pool_liquidity_proxy.apply_segment_files", fake_apply)

    state = rfs.compute_liquidity_state_for_scan(
        raw_dir=tmp_path, resolved_pools={}, liquidity_state_file=None
    )
    assert state["pool_usd_volume"] == {"0xaaa": 42.0}
    assert calls["applied"] == [["seg_a.jsonl", "seg_b.jsonl"]]
    assert not (tmp_path / "liquidity_state.json").exists()


def test_compute_liquidity_state_for_scan_persists_when_state_file_given(tmp_path: Path):
    from tools import radar_full_scanner as rfs
    from tools.pool_liquidity_proxy import load_state

    state_path = tmp_path / "liquidity_state.json"
    empty_raw_dir = tmp_path / "raw_capture_empty"
    empty_raw_dir.mkdir()

    state = rfs.compute_liquidity_state_for_scan(
        raw_dir=empty_raw_dir, resolved_pools={}, liquidity_state_file=state_path
    )
    assert state_path.exists()
    reloaded = load_state(state_path)
    assert reloaded["schema_version"] == state["schema_version"]
