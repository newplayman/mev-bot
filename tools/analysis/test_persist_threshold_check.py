"""
tools/analysis/test_persist_threshold_check.py -- Unit tests for persistence threshold validator.

Covers:
  - Canonical pool key normalization (case-insensitivity, 0x prefix).
  - Key ordering in lookup (min:max and max:min).
  - Unhit pairs and insufficient sample handling.
  - Threshold equality boundary (exact equal is passed, strictly greater is blocked).
  - Sweep modes: pass vs block for unhit/insufficient.
  - End-to-end synthetic pipeline with temporary directories.
"""
import json
from pathlib import Path
import pytest

from tools.analysis.persist_threshold_check import (
    canonical_pool_key,
    make_pair_key,
    lookup_pair,
    analyze_threshold_sweep,
    analyze_dropped_signals,
    analyze_table_distribution,
    load_window_orders,
    main,
)


def test_canonical_pool_key():
    assert canonical_pool_key("0xABCDEF1234") == "0xabcdef1234"
    assert canonical_pool_key("ABCDEF1234") == "0xabcdef1234"
    assert canonical_pool_key("  0x1122  ") == "0x1122"
    assert canonical_pool_key("") == ""
    assert canonical_pool_key(None) == ""


def test_lookup_pair_ordering_and_case():
    pool_a = "0x1111111111111111111111111111111111111111"
    pool_b = "0x2222222222222222222222222222222222222222"
    key_canonical = f"{pool_a}:{pool_b}"

    table = {
        key_canonical: {
            "close_le1_frac": 0.15,
            "duration_p50": 10.0,
            "insufficient": False,
        }
    }

    # 1. Standard order
    k, val = lookup_pair(table, pool_a, pool_b)
    assert k == key_canonical
    assert val["close_le1_frac"] == 0.15

    # 2. Reversed order
    k, val = lookup_pair(table, pool_b, pool_a)
    assert k == key_canonical
    assert val["close_le1_frac"] == 0.15

    # 3. Uppercase inputs
    k, val = lookup_pair(table, pool_b.upper(), pool_a.upper())
    assert k == key_canonical
    assert val["close_le1_frac"] == 0.15

    # 4. Table with reversed key
    table_reversed = {
        f"{pool_b}:{pool_a}": {
            "close_le1_frac": 0.25,
            "insufficient": False,
        }
    }
    k, val = lookup_pair(table_reversed, pool_a, pool_b)
    assert k == f"{pool_b}:{pool_a}"
    assert val["close_le1_frac"] == 0.25

    # 5. Unhit pair
    k, val = lookup_pair(table, pool_a, "0x3333333333333333333333333333333333333333")
    assert k is None
    assert val is None


def test_threshold_equality_boundary():
    """
    Test exact boundary condition:
    Opportunity should be passed when close_le1_frac <= max_close_le1_frac.
    Opportunity should be blocked when close_le1_frac > max_close_le1_frac.
    """
    pool_equal = "0x1111"
    pool_above = "0x2222"
    pool_below = "0x3333"
    pool_peer = "0x9999"

    table = {
        f"{pool_equal}:{pool_peer}": {"close_le1_frac": 0.20, "insufficient": False},
        f"{pool_above}:{pool_peer}": {"close_le1_frac": 0.200001, "insufficient": False},
        f"{pool_below}:{pool_peer}": {"close_le1_frac": 0.199999, "insufficient": False},
    }

    orders = [
        {"order_id": "eq", "pool_cheap": pool_equal, "pool_expensive": pool_peer, "is_competitor_qb1": False},
        {"order_id": "ab", "pool_cheap": pool_above, "pool_expensive": pool_peer, "is_competitor_qb1": True},
        {"order_id": "bl", "pool_cheap": pool_below, "pool_expensive": pool_peer, "is_competitor_qb1": False},
    ]

    sweep = analyze_threshold_sweep(orders, table, thresholds=[0.20], modes=["pass"])
    assert len(sweep) == 1
    res = sweep[0]

    # Only "ab" (0.200001 > 0.20) should be blocked.
    # "eq" (0.20 <= 0.20) and "bl" (0.199999 <= 0.20) should pass!
    assert res["blocked_total"] == 1
    assert res["blocked_stolen"] == 1
    assert res["blocked_other"] == 0
    assert res["passed_total"] == 2


def test_sweep_modes_pass_vs_block():
    """
    Test pass vs block handling for unhit pairs and insufficient samples.
    """
    p_suff = "0x1000"
    p_insuf = "0x2000"
    p_unhit = "0x3000"
    peer = "0x9000"

    table = {
        f"{p_suff}:{peer}": {"close_le1_frac": 0.10, "insufficient": False},
        f"{p_insuf}:{peer}": {"close_le1_frac": 0.50, "insufficient": True},
    }

    orders = [
        {"order_id": "suff_ok", "pool_cheap": p_suff, "pool_expensive": peer, "is_competitor_qb1": False},
        {"order_id": "insuf_o", "pool_cheap": p_insuf, "pool_expensive": peer, "is_competitor_qb1": True},
        {"order_id": "unhit_o", "pool_cheap": p_unhit, "pool_expensive": peer, "is_competitor_qb1": False},
    ]

    sweep = analyze_threshold_sweep(orders, table, thresholds=[0.15], modes=["pass", "block"])
    assert len(sweep) == 2

    # Mode: pass -> unhit & insufficient are passed. suff_ok (0.10 <= 0.15) passes. Blocked = 0.
    res_pass = next(r for r in sweep if r["mode"] == "pass")
    assert res_pass["blocked_total"] == 0
    assert res_pass["passed_total"] == 3

    # Mode: block -> unhit & insufficient are blocked (2 blocked). suff_ok passes (1 passed).
    res_block = next(r for r in sweep if r["mode"] == "block")
    assert res_block["blocked_total"] == 2
    assert res_block["blocked_stolen"] == 1  # insuf_o was stolen
    assert res_block["blocked_other"] == 1   # unhit_o was other
    assert res_block["passed_total"] == 1


def test_end_to_end_synthetic_pipeline(tmp_path: Path):
    """
    End-to-end integration test with synthetic table and synthetic window directory.
    """
    # 1. Create synthetic table
    pa = "0x1111111111111111111111111111111111111111"
    pb = "0x2222222222222222222222222222222222222222"
    pc = "0x3333333333333333333333333333333333333333"

    table_data = {
        f"{pa}:{pb}": {
            "close_le1_frac": 0.35,
            "duration_p50": 3.0,
            "uncensored_n": 50,
            "insufficient": False,
        },
        f"{pb}:{pc}": {
            "close_le1_frac": 0.05,
            "duration_p50": 100.0,
            "uncensored_n": 2,
            "insufficient": True,
        },
    }
    table_file = tmp_path / "test_table.json"
    table_file.write_text(json.dumps(table_data), encoding="utf-8")

    # 2. Create synthetic window directory
    win_dir = tmp_path / "window_synthetic"
    (win_dir / "run").mkdir(parents=True)
    (win_dir / "skips").mkdir(parents=True)

    # skips.jsonl
    skips_content = [
        {
            "order_id": "ord-1",
            "quote_block": 100,
            "mined_block": 103,
            "settled_result": "skipped_onchain",
            "attribution": "EATEN_BY_OTHER_ARB",
            "intervening_events": [{"block": 101, "is_competitor": True}],
        },
        {
            "order_id": "ord-2",
            "quote_block": 200,
            "mined_block": 202,
            "settled_result": "skipped_onchain",
            "attribution": "UNRELATED_SWAPS_ONLY",
            "intervening_events": [{"block": 201, "is_competitor": False}],
        },
    ]
    with open(win_dir / "skips" / "skips.jsonl", "w", encoding="utf-8") as f:
        for item in skips_content:
            f.write(json.dumps(item) + "\n")

    # simulate.jsonl (pool cheap/expensive)
    sim_content = [
        {"order_id": "ord-1", "pool_cheap": pb.upper(), "pool_expensive": pa.upper()},  # reversed & uppercase
        {"order_id": "ord-2", "pool_cheap": pb, "pool_expensive": pc},
    ]
    with open(win_dir / "run" / "simulate.jsonl", "w", encoding="utf-8") as f:
        for item in sim_content:
            f.write(json.dumps(item) + "\n")

    # dropped_signals.jsonl
    dropped_content = [
        {"pool_cheap": pa, "pool_expensive": pb, "gap_bps": 10.0, "excess_bps": 5.0},
    ]
    with open(win_dir / "run" / "dropped_signals.jsonl", "w", encoding="utf-8") as f:
        for item in dropped_content:
            f.write(json.dumps(item) + "\n")

    out_md = tmp_path / "out.md"
    out_json = tmp_path / "out.json"

    # Run main CLI
    ret = main([
        "--table", str(table_file),
        "--window-dir", str(win_dir),
        "--out-md", str(out_md),
        "--out-json", str(out_json),
    ])
    assert ret == 0
    assert out_md.is_file()
    assert out_json.is_file()

    md_text = out_md.read_text(encoding="utf-8")
    assert "ord-1" in md_text
    assert "ord-2" in md_text
    assert "EATEN_BY_OTHER_ARB" in md_text

    json_data = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(json_data["orders"]) == 2
    assert json_data["total_dropped_signals"] == 1
    assert "test_table" in json_data["sweep_by_table"]
