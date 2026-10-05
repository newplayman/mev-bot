#!/usr/bin/env python3
"""
Unit tests for tools/persistence_table.py.
Verifies:
  - Canonical unordered pair keys (pool_a, pool_b sorting)
  - Left-censored exclusion
  - Censored episodes excluded from duration & closed denominator
  - Accurate median (p50) and nearest-rank p25 (exact match with statistics.median)
  - Accurate close_le1_frac (denominator is uncensored count)
  - Insufficient sample marking based on uncensored_n < min_samples (MAJOR-4)
  - Censored long fraction (censored_long_frac)
  - W3 censored gap bias fix (9 long censored + 1 short closed -> insufficient)
  - Deduplication by episode_id across inputs
  - Filtering of non-CROSS_POOL and hurdle_status == UNKNOWN
  - Bad line rate threshold (> 0.1% exits with non-zero)
  - Compact JSON output by default vs --full output
  - Memory limit (< 300 MB for 500k synthetic episodes) and --max-rss-mb exit
  - sha256 exact byte match (mutant P15 killer)
  - Arbitrage close fraction denominator is uncensored_n (mutant P22 killer)
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import resource
import statistics
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest
from tools.persistence_table import (
    build_persistence_table,
    canonical_pool_key,
    generate_markdown_summary,
    get_rss_mb,
    iter_episodes_from_file,
    load_persistence_table,
    main as cli_main,
    make_pair_key,
)


def test_canonical_pool_key_and_make_pair_key():
    p1 = "0xABCDEF1234567890abcdef1234567890ABCDEF12"
    p2 = "0x1234567890abcdef1234567890abcdef12345678"
    p1_lower = p1.lower()
    p2_lower = p2.lower()

    assert canonical_pool_key(p1) == p1_lower
    assert canonical_pool_key(p2[2:]) == p2_lower  # without 0x prefix

    # Key must be sorted regardless of argument order
    k1 = make_pair_key(p1, p2)
    k2 = make_pair_key(p2, p1)
    assert k1 == k2
    assert k1 == f"{p2_lower}:{p1_lower}"


def test_left_censored_episodes_completely_excluded():
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    episodes = [
        {"pool_a": pa, "pool_b": pb, "left_censored": True, "duration_blocks": 5, "censored": False, "open_block": 100},
        {"pool_a": pa, "pool_b": pb, "left_censored": False, "duration_blocks": 10, "censored": False, "open_block": 101},
    ]

    table, meta = build_persistence_table(episodes, min_samples=1)
    key = make_pair_key(pa, pb)
    assert key in table
    entry = table[key]
    assert entry["n"] == 1
    assert entry["uncensored_n"] == 1
    assert entry["duration_p50"] == 10.0
    assert entry["last_seen_block"] == 101
    assert meta["left_censored_excluded"] == 1
    assert meta["valid_episodes"] == 1


def test_censored_episodes_excluded_from_duration_and_le1():
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    episodes = [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 1, "censored": False, "open_block": 10},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 9, "censored": False, "open_block": 11},
    ] + [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 999, "censored": True, "open_block": 12 + i}
        for i in range(8)
    ]

    table, meta = build_persistence_table(episodes, min_samples=5)
    key = make_pair_key(pa, pb)
    entry = table[key]

    assert entry["n"] == 10
    assert entry["uncensored_n"] == 2
    assert entry["censored_n"] == 8
    assert entry["duration_p50"] == 5.0
    assert entry["close_le1_frac"] == 0.5
    assert entry["p_duration_le1"] == 0.5
    # MAJOR-4: insufficient based on uncensored_n < min_samples (2 < 5 -> True)
    assert entry["insufficient"] is True


def test_censored_long_frac_boundary_and_alive_flag():
    """Mutants N22 and N23 killers: censored_long_frac strictly includes dur == threshold and alive_end_of_plus3."""
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    key = make_pair_key(pa, pb)
    # 1. Exact boundary dur == censored_long_threshold (default 3) -> MUST count as censored_long
    eps_exact = [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 3, "censored": True, "open_block": 1},
    ]
    tbl_exact, _ = build_persistence_table(eps_exact, censored_long_threshold=3)
    assert tbl_exact[key]["censored_long_frac"] == 1.0, "N22 killer: dur == threshold must count"

    # 2. alive_end_of_plus3 flag when duration_blocks is None or < 3
    eps_alive = [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 1, "censored": True, "open_block": 1, "alive_end_of_plus3": True},
    ]
    tbl_alive, _ = build_persistence_table(eps_alive, censored_long_threshold=3)
    assert tbl_alive[key]["censored_long_frac"] == 1.0, "N23 killer: alive_end_of_plus3 must count"


def test_p50_is_true_median_not_mean():
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    episodes = [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 1, "censored": False, "open_block": 1},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 1, "censored": False, "open_block": 2},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 100, "censored": False, "open_block": 3},
    ]
    table, _ = build_persistence_table(episodes, min_samples=1)
    key = make_pair_key(pa, pb)
    entry = table[key]
    assert entry["duration_p50"] == 1.0
    assert entry["duration_p50"] != statistics.mean([1, 1, 100])


def test_quantile_exact_equivalence_with_statistics_median():
    """BLOCKER-1: Histogram streaming quantiles must match statistics.median and ceil(0.25n) identically."""
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    key = make_pair_key(pa, pb)

    # Even sample sizes, odd sample sizes, repeats, multi-value distributions
    test_cases = [
        [1, 2, 3, 4],            # median 2.5, p25 1.0
        [1, 2, 3],               # median 2.0, p25 1.0
        [7],                     # median 7.0, p25 7.0
        [5, 5, 5, 5, 5],         # median 5.0, p25 5.0
        [10, 20, 30, 40, 50, 60],# median 35.0, p25 20.0 (ceil(0.25*6)=2 -> s[1]=20)
        [3, 1, 4, 1, 5, 9, 2, 6],# unsorted input
    ]

    for durs in test_cases:
        eps = [{"pool_a": pa, "pool_b": pb, "duration_blocks": d, "censored": False, "open_block": i} for i, d in enumerate(durs)]
        table, _ = build_persistence_table(eps, min_samples=1)
        entry = table[key]

        sorted_d = sorted(durs)
        expected_median = float(statistics.median(sorted_d))
        k = max(1, math.ceil(0.25 * len(sorted_d)))
        expected_p25 = float(sorted_d[k - 1])

        assert entry["duration_p50"] == expected_median, f"p50 mismatch for {durs}: got {entry['duration_p50']}, expected {expected_median}"
        assert entry["duration_p25"] == expected_p25, f"p25 mismatch for {durs}: got {entry['duration_p25']}, expected {expected_p25}"


def test_major4_censored_gap_bias_w3():
    """
    MAJOR-4: Review witness W3:
    10 episodes total: 9 gap-censored long-lived (duration 500 blocks, alive) + 1 closed after 1 block.
    Pre-fix: n=10 >= 5 -> insufficient=False, duration_p50=1.0, close_le1_frac=1.0 (incorrectly dropped as short-lived).
    Fix: uncensored_n=1 < 5 -> insufficient=True, censored_long_frac=0.9.
    """
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    key = make_pair_key(pa, pb)

    eps = [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 500, "censored": True, "open_block": 100 + i, "alive_end_of_plus3": True}
        for i in range(9)
    ] + [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 1, "censored": False, "open_block": 5, "alive_end_of_plus3": False, "is_arbitrage_close": True}
    ]

    table, meta = build_persistence_table(eps, min_samples=5)
    e = table[key]

    assert e["n"] == 10
    assert e["uncensored_n"] == 1
    assert e["censored_n"] == 9
    assert e["duration_p50"] == 1.0
    assert e["close_le1_frac"] == 1.0
    assert e["insufficient"] is True  # MAJOR-4: MUST be insufficient because uncensored_n=1 < 5
    assert e["censored_long_frac"] == 0.9  # 9 of 10 are long-lived censored episodes
    assert meta["insufficient_pairs"] == 1
    assert meta["sufficient_pairs"] == 0


def test_mutant_p22_arbitrage_close_frac_denominator():
    """Mutant P22: arbitrage_close_frac denominator MUST be uncensored_n, not total n."""
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    key = make_pair_key(pa, pb)

    # 2 uncensored: 1 arb-close, 1 not arb-close -> arb_close_frac = 1/2 = 0.5
    # 8 censored: total n = 10. If denominator were n, arb_close_frac would be 0.1
    eps = [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 5, "censored": False, "open_block": 10, "is_arbitrage_close": True},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 5, "censored": False, "open_block": 11, "is_arbitrage_close": False},
    ] + [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 50, "censored": True, "open_block": 20 + i}
        for i in range(8)
    ]

    table, _ = build_persistence_table(eps, min_samples=1)
    e = table[key]
    assert e["uncensored_n"] == 2
    assert e["n"] == 10
    assert e["arbitrage_close_frac"] == 0.5  # 1 / 2 = 0.5, NOT 1 / 10 = 0.1


def test_minor5_cross_pool_and_hurdle_filtering():
    """MINOR-5: Exclude TRIANGLE episodes and hurdle_status == UNKNOWN."""
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    key = make_pair_key(pa, pb)

    eps = [
        {"pool_a": pa, "pool_b": pb, "type": "CROSS_POOL", "hurdle_status": "OK", "duration_blocks": 5, "censored": False, "open_block": 1},
        {"pool_a": pa, "pool_b": pb, "type": "TRIANGLE", "duration_blocks": 50, "censored": False, "open_block": 2},
        {"pool_a": pa, "pool_b": pb, "type": "CROSS_POOL", "hurdle_status": "UNKNOWN", "duration_blocks": 10, "censored": False, "open_block": 3},
    ]
    table, meta = build_persistence_table(eps, min_samples=1)
    assert meta["excluded_type_or_hurdle"] == 2
    assert table[key]["n"] == 1
    assert table[key]["duration_p50"] == 5.0


def test_minor6_episode_id_dedup():
    """MINOR-6: Multiple inputs with identical episode_id deduplicated."""
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    key = make_pair_key(pa, pb)

    eps = [
        {"episode_id": 101, "pool_a": pa, "pool_b": pb, "duration_blocks": 5, "censored": False, "open_block": 1},
        {"episode_id": 102, "pool_a": pa, "pool_b": pb, "duration_blocks": 6, "censored": False, "open_block": 2},
    ]
    # Feed list twice
    table, meta = build_persistence_table(eps + eps, min_samples=1)
    assert meta["dedup_dropped"] == 2
    assert table[key]["n"] == 2


def test_bad_line_rate_handling(tmp_path: Path):
    """MINOR: Corrupt lines > 0.1% raises RuntimeError, <= 0.1% tolerated."""
    # 1000 lines with 5 corrupted lines (0.5% > 0.1%)
    f_bad = tmp_path / "bad.jsonl"
    with open(f_bad, "w", encoding="utf-8") as fh:
        for i in range(1000):
            if i < 5:
                fh.write("corrupted JSON line {{{ invalid\n")
            else:
                fh.write(json.dumps({"pool_a": "0x11", "pool_b": "0x22", "duration_blocks": 1}) + "\n")

    with pytest.raises(RuntimeError, match="Bad line rate.*exceeded"):
        list(iter_episodes_from_file(f_bad))

    # 1000 lines with only 1 corrupted line (0.1% <= 0.1%)
    f_ok = tmp_path / "ok.jsonl"
    with open(f_ok, "w", encoding="utf-8") as fh:
        fh.write("one corrupted line\n")
        for i in range(999):
            fh.write(json.dumps({"pool_a": "0x11", "pool_b": "0x22", "duration_blocks": 1}) + "\n")

    items = list(iter_episodes_from_file(f_ok))
    assert len(items) == 999


def test_cli_compact_default_and_full(tmp_path: Path):
    """Test default compact JSON (compact filter fields) and --full (all 15 fields)."""
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    key = make_pair_key(pa, pb)

    ep_file = tmp_path / "episodes.jsonl"
    data = [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 5, "censored": False, "open_block": 100, "alive_end_of_plus3": True, "is_arbitrage_close": True},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 1, "censored": False, "open_block": 101, "alive_end_of_plus3": False, "is_arbitrage_close": False},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 10, "censored": False, "open_block": 102, "alive_end_of_plus3": True, "is_arbitrage_close": True},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 20, "censored": False, "open_block": 103, "alive_end_of_plus3": True, "is_competitor_close": True},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 30, "censored": False, "open_block": 104, "alive_end_of_plus3": True, "is_arbitrage_close": False},
    ]
    with open(ep_file, "w", encoding="utf-8") as f:
        for d in data:
            f.write(json.dumps(d) + "\n")

    # 1. Default run: compact JSON
    out_compact = tmp_path / "compact.json"
    rc = cli_main([str(ep_file), "--out-json", str(out_compact), "--min-samples", "5"])
    assert rc == 0
    raw_compact = out_compact.read_text(encoding="utf-8")
    assert "\n" not in raw_compact  # No newlines (compact)
    table_c, sha_c = load_persistence_table(out_compact)
    # Mutant P15 check: sha256 must match entire bytes exactly
    assert sha_c == hashlib.sha256(out_compact.read_bytes()).hexdigest()
    assert key in table_c
    assert "duration_p50" in table_c[key]
    assert "close_le1_frac" in table_c[key]
    assert "insufficient" in table_c[key]
    assert "pool_a" not in table_c[key]  # Compact does not duplicate pool_a/b
    assert table_c[key]["insufficient"] is False

    # 2. --full run: full JSON
    out_full = tmp_path / "full.json"
    out_md = tmp_path / "summary.md"
    rc_full = cli_main([str(ep_file), "--out-json", str(out_full), "--out-md", str(out_md), "--min-samples", "5", "--full"])
    assert rc_full == 0
    table_f, sha_f = load_persistence_table(out_full)
    assert sha_f == hashlib.sha256(out_full.read_bytes()).hexdigest()
    assert table_f[key]["n"] == 5
    assert table_f[key]["uncensored_n"] == 5
    assert table_f[key]["duration_p50"] == 10.0
    assert table_f[key]["duration_p25"] == 5.0
    assert table_f[key]["close_le1_frac"] == 0.2
    assert table_f[key]["arbitrage_close_frac"] == 0.6
    assert table_f[key]["pool_a"] == min(pa.lower(), pb.lower())
    assert table_f[key]["insufficient"] is False


def test_max_rss_mb_exceeded_exits():
    """Verify max_rss_mb limit violation in build_persistence_table raises RuntimeError (MINOR-F)."""
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    eps = [{"pool_a": pa, "pool_b": pb, "duration_blocks": 5, "censored": False, "open_block": 1}]
    with pytest.raises(RuntimeError, match="Maximum RSS exceeded"):
        build_persistence_table(eps, max_rss_mb=0.0001)  # Exceeds immediately


def test_max_rss_mb_exceeded_cli_exit(tmp_path: Path):
    """MINOR-F: CLI main() catches RuntimeError and exits with code 1."""
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    ep_file = tmp_path / "eps.jsonl"
    ep_file.write_text(json.dumps({"pool_a": pa, "pool_b": pb, "duration_blocks": 5, "open_block": 1}) + "\n", encoding="utf-8")
    out_file = tmp_path / "out.json"
    rc = cli_main([str(ep_file), "--out-json", str(out_file), "--max-rss-mb", "0.0001"])
    assert rc == 1
    assert not out_file.exists()


def test_periodic_rss_guard_exceeded(monkeypatch: pytest.MonkeyPatch):
    """Mutant N16 killer: periodic RSS check at 1,000,000 episodes raises RuntimeError when max_rss_mb exceeded."""
    def _gen_1m_episodes():
        for i in range(1_000_001):
            yield {
                "episode_id": i,
                "type": "CROSS_POOL",
                "hurdle_status": "OK",
                "pool_a": "0x1111111111111111111111111111111111111111",
                "pool_b": "0x2222222222222222222222222222222222222222",
                "open_block": 100,
            }

    import tools.persistence_table as pt_mod
    rss_calls = 0
    def mock_rss():
        nonlocal rss_calls
        rss_calls += 1
        if rss_calls == 1:
            return 5000.0  # periodic check triggers RuntimeError
        return 10.0  # final check is below limit
    monkeypatch.setattr(pt_mod, "get_rss_mb", mock_rss)
    with pytest.raises(RuntimeError, match="Maximum RSS exceeded"):
        build_persistence_table(_gen_1m_episodes(), max_rss_mb=4000.0)
    assert rss_calls == 1, "Must fail at periodic check, before final check"


def test_streaming_memory_under_500k_episodes():
    """
    BLOCKER-1 benchmark:
    Stream 500,000 synthetic episodes across 5,000 pool pairs.
    Verify memory growth < 300 MB.
    """
    pa_base = "0x111111111111111111111111111111111111"
    pb_base = "0x222222222222222222222222222222222222"

    def _gen_episodes(n_total: int):
        for i in range(n_total):
            pair_idx = i % 5000
            pa = f"{pa_base}{pair_idx:04x}"
            pb = f"{pb_base}{pair_idx:04x}"
            # Include realistic synthetic large fields to test that episode dicts are not retained
            yield {
                "episode_id": i + 1,
                "type": "CROSS_POOL",
                "hurdle_status": "OK",
                "pool_a": pa,
                "pool_b": pb,
                "duration_blocks": (i % 20) + 1,
                "censored": (i % 10 == 0),
                "open_block": 1000 + i,
                "alive_end_of_plus3": (i % 3 != 0),
                "is_arbitrage_close": (i % 4 == 0),
                "state_open": {"huge_string": "x" * 200, "extra": list(range(10))},
            }

    rss_before = get_rss_mb()
    t0 = time.time()
    table, meta = build_persistence_table(_gen_episodes(500_000), min_samples=5)
    t1 = time.time()
    rss_after = get_rss_mb()
    rss_growth = rss_after - rss_before

    print(f"\n[BENCHMARK] 500k episodes: time={t1 - t0:.2f}s, RSS before={rss_before:.1f} MB, after={rss_after:.1f} MB, growth={rss_growth:.1f} MB, pairs={len(table)}")
    assert len(table) == 5000
    assert meta["unique_pairs"] == 5000
    assert rss_growth < 300.0, f"Memory growth exceeded 300 MB: {rss_growth:.1f} MB"

