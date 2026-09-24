#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_v2_excess_cap.py: Zero-network coverage for R14-EXCAP's implausible-excess
exclusion filter.

Background: a live V4 full-coverage rerun showed net_positive_count collapsing from
422/4000 to 8/4000 because the top-3000 (by peak_excess_bps) tail stratum became
saturated with implausible-peak-excess V4/V4 garbage-pool mispricings, crowding real
opportunities into the thinly-sampled body layers. filter_implausible_excess_episodes()
removes episodes above max_excess_bps from the sampling population BEFORE
stratified_sample_neyman ever sees it.

Covers:
1. Exclusion count, excluded-distribution (p10/p50/max), and venue-combo-top5 are
   computed correctly against a hand-picked, hand-computed episode set.
2. The exclusion genuinely happens BEFORE stratified sampling: an excluded episode_id
   never appears in stratified_sample_neyman's output, even when the tail stratum is
   sized large enough that it would otherwise have room for it.
3. max_excess_bps is folded into the sampling fingerprint as a top-level field (it
   changes the sampling population, unlike v2_min_depth_usd's quote_params group): a
   resume with a different max_excess_bps, or against a fingerprint that never had the
   field at all (a genuinely pre-R14-EXCAP checkpoint), is refused.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from tools.radar_full_scanner import (
    MAX_EXCESS_BPS_DEFAULT,
    ResumeMismatchError,
    compute_percentile_summary,
    compute_sampling_fingerprint,
    filter_implausible_excess_episodes,
    stratified_sample_neyman,
    validate_resume_consistency,
    write_sampling_meta,
)


# ---------------------------------------------------------------------------
# 1. compute_percentile_summary: hand-computed exact values (shared helper, tested
#    independently of the exclusion filter that consumes it).
# ---------------------------------------------------------------------------

def test_compute_percentile_summary_hand_computed():
    # sorted = [60000, 70000, 80000], n=3.
    # p10: k=(3-1)*0.1=0.2 -> interpolate index0/1: 60000*(1-0.2) + 70000*0.2 = 62000.0
    # p50: k=(3-1)*0.5=1.0 -> exact index 1 = 70000.0
    # max = 80000.0
    summary = compute_percentile_summary([60000.0, 70000.0, 80000.0], percentiles=(0.10, 0.50))
    assert summary == {"count": 3, "p10": 62000.0, "p50": 70000.0, "max": 80000.0}


def test_compute_percentile_summary_empty_is_degenerate_all_none():
    summary = compute_percentile_summary([], percentiles=(0.10, 0.50))
    assert summary == {"count": 0, "p10": None, "p50": None, "max": None}


# ---------------------------------------------------------------------------
# 2. filter_implausible_excess_episodes: exclusion count, distribution, venue top5.
# ---------------------------------------------------------------------------

def _episode(ep_id: str, peak_excess_bps: float, venue_a: str, venue_b: str):
    return {
        "episode_id": ep_id,
        "peak_excess_bps": peak_excess_bps,
        "venue_a": venue_a,
        "venue_b": venue_b,
    }


def test_filter_implausible_excess_episodes_hand_computed():
    episodes = [
        _episode("e1", 100.0, "uniswap_v3", "uniswap_v3"),
        _episode("e2", 60000.0, "v4_a", "v4_b"),
        _episode("e3", 70000.0, "v4_a", "v4_b"),
        _episode("e4", 80000.0, "v4_c", "v4_d"),
        _episode("e5", 200.0, "uniswap_v3", "uniswap_v3"),
    ]

    kept, report = filter_implausible_excess_episodes(episodes, max_excess_bps=50000.0)

    assert [ep["episode_id"] for ep in kept] == ["e1", "e5"]
    assert report["max_excess_bps"] == 50000.0
    assert report["total_before_exclusion"] == 5
    assert report["total_after_exclusion"] == 2
    assert report["excluded_implausible_excess_count"] == 3

    dist = report["excluded_peak_excess_bps_distribution"]
    assert dist == {"count": 3, "p10": 62000.0, "p50": 70000.0, "max": 80000.0}

    assert report["excluded_venue_combo_top5"] == [
        {"venue_a": "v4_a", "venue_b": "v4_b", "count": 2},
        {"venue_a": "v4_c", "venue_b": "v4_d", "count": 1},
    ]


def test_filter_implausible_excess_episodes_none_excluded_is_degenerate():
    episodes = [_episode("e1", 100.0, "uniswap_v3", "uniswap_v3")]
    kept, report = filter_implausible_excess_episodes(episodes, max_excess_bps=MAX_EXCESS_BPS_DEFAULT)
    assert kept == episodes
    assert report["excluded_implausible_excess_count"] == 0
    assert report["total_before_exclusion"] == report["total_after_exclusion"] == 1
    # DEGENERATE: no excluded samples, distribution must be all-None, not a fabricated 0.
    assert report["excluded_peak_excess_bps_distribution"] == {"count": 0, "p10": None, "p50": None, "max": None}
    assert report["excluded_venue_combo_top5"] == []


# ---------------------------------------------------------------------------
# 3. The exclusion happens BEFORE stratified sampling: an excluded episode_id must never
#    reach stratified_sample_neyman's output, even with a tail large enough to have
#    otherwise included it.
# ---------------------------------------------------------------------------

def test_excluded_episodes_never_reach_stratified_sampling():
    episodes = [
        _episode("keep-1", 100.0, "uniswap_v3", "uniswap_v3"),
        _episode("keep-2", 200.0, "uniswap_v3", "uniswap_v3"),
        _episode("garbage-1", 60000.0, "v4_a", "v4_b"),
        _episode("garbage-2", 70000.0, "v4_a", "v4_b"),
        _episode("garbage-3", 80000.0, "v4_c", "v4_d"),
    ]

    kept, report = filter_implausible_excess_episodes(episodes, max_excess_bps=50000.0)
    assert report["excluded_implausible_excess_count"] == 3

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


# ---------------------------------------------------------------------------
# 4. max_excess_bps resume-fingerprint guard.
# ---------------------------------------------------------------------------

def _fp(max_excess_bps):
    return compute_sampling_fingerprint(
        [{"episode_id": "a"}],
        tail_count=1,
        body_strata_count=0,
        samples_per_stratum=0,
        random_seed=42,
        max_freshness_blocks=50,
        max_excess_bps=max_excess_bps,
    )


def test_identical_max_excess_bps_resumes_fine():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(50000.0))
        validate_resume_consistency(ck, _fp(50000.0))  # must not raise


def test_differing_max_excess_bps_refuses_resume():
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        write_sampling_meta(ck, _fp(50000.0))
        with pytest.raises(ResumeMismatchError, match="max_excess_bps"):
            validate_resume_consistency(ck, _fp(30000.0))


def test_partial_missing_max_excess_bps_field_entirely_refuses_resume():
    """Simulates a genuinely pre-R14-EXCAP checkpoint whose fingerprint never had a
    "max_excess_bps" key at all (None, from before this parameter existed)."""
    with tempfile.TemporaryDirectory() as d:
        ck = Path(d) / "out.json.partial.jsonl"
        old_meta = compute_sampling_fingerprint(
            [{"episode_id": "a"}],
            tail_count=1,
            body_strata_count=0,
            samples_per_stratum=0,
            random_seed=42,
            max_freshness_blocks=50,
            # max_excess_bps omitted entirely -> defaults to None inside the fingerprint.
        )
        write_sampling_meta(ck, old_meta)
        with pytest.raises(ResumeMismatchError, match="max_excess_bps"):
            validate_resume_consistency(ck, _fp(MAX_EXCESS_BPS_DEFAULT))
