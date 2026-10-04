#!/usr/bin/env python3
"""
Unit tests for tools/persistence_table.py.
Verifies:
  - Canonical unordered pair keys (pool_a, pool_b sorting)
  - Left-censored exclusion
  - Censored episodes excluded from duration & closed denominator
  - Accurate median (p50) and nearest-rank p25
  - Accurate close_le1_frac (denominator is uncensored count)
  - Insufficient sample marking (n < 5)
  - JSON and Markdown export
  - load_persistence_table round-trip and sha256
"""
import gzip
import json
import statistics
from pathlib import Path

import pytest
from tools.persistence_table import (
    build_persistence_table,
    canonical_pool_key,
    generate_markdown_summary,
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

    table, meta = build_persistence_table(episodes, min_samples=2)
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
    # 2 uncensored: duration 1 and 9 (median=5.0, mean=5.0)
    # 8 censored: duration 999
    # If censored were included, duration p50 would be 999.0
    # Also for close_le1_frac: 1 of 2 uncensored is <= 1 -> 0.5.
    # If denominator were n (10), it would be 0.1 (wrong).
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
    assert entry["insufficient"] is False


def test_p50_is_true_median_not_mean():
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    # durations: [1, 1, 100]
    # median = 1.0, mean = 34.0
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


def test_insufficient_sample_marking():
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    # 4 episodes (< 5)
    episodes = [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 10, "censored": False, "open_block": i}
        for i in range(4)
    ]
    table, meta = build_persistence_table(episodes, min_samples=5)
    key = make_pair_key(pa, pb)
    assert table[key]["insufficient"] is True
    assert meta["insufficient_pairs"] == 1
    assert meta["sufficient_pairs"] == 0

    # 5 episodes (>= 5)
    episodes.append({"pool_a": pa, "pool_b": pb, "duration_blocks": 10, "censored": False, "open_block": 5})
    table2, meta2 = build_persistence_table(episodes, min_samples=5)
    assert table2[key]["insufficient"] is False
    assert meta2["sufficient_pairs"] == 1
    assert meta2["insufficient_pairs"] == 0


def test_cli_and_load_persistence_table(tmp_path: Path):
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    ep_file = tmp_path / "episodes.jsonl.gz"
    out_json = tmp_path / "persistence_table.json"
    out_md = tmp_path / "REPORT.md"

    data = [
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 5, "censored": False, "open_block": 100, "alive_end_of_plus3": True, "is_arbitrage_close": True},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 1, "censored": False, "open_block": 101, "alive_end_of_plus3": False, "is_arbitrage_close": False},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 10, "censored": False, "open_block": 102, "alive_end_of_plus3": True, "is_arbitrage_close": True},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 20, "censored": False, "open_block": 103, "alive_end_of_plus3": True, "is_competitor_close": True},
        {"pool_a": pa, "pool_b": pb, "duration_blocks": 30, "censored": False, "open_block": 104, "alive_end_of_plus3": True, "is_arbitrage_close": False},
    ]

    with gzip.open(ep_file, "wt", encoding="utf-8") as f:
        for d in data:
            f.write(json.dumps(d) + "\n")

    rc = cli_main([str(ep_file), "--out-json", str(out_json), "--out-md", str(out_md)])
    assert rc == 0
    assert out_json.is_file()
    assert out_md.is_file()

    table, sha256_hex = load_persistence_table(out_json)
    key = make_pair_key(pa, pb)
    assert key in table
    assert len(sha256_hex) == 64
    assert table[key]["n"] == 5
    assert table[key]["duration_p50"] == 10.0
    assert table[key]["duration_p25"] == 5.0
    assert table[key]["close_le1_frac"] == 0.2
    assert table[key]["p_alive_end_of_plus3"] == 0.8
    assert table[key]["arbitrage_close_frac"] == 0.6  # 3 of 5 are arbitrage/competitor
    assert table[key]["last_seen_block"] == 104
    assert table[key]["insufficient"] is False

    md_content = out_md.read_text(encoding="utf-8")
    assert "池对历史持续性分析摘要" in md_content
    assert "未截尾 duration p50" in md_content
