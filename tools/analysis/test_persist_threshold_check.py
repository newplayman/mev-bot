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
    compute_roc_auc,
    delta_bucket,
    find_signal_runs,
    load_and_join_signal_runs,
    fold_signals_to_events,
    analyze_delta_distribution,
    analyze_signal_predictive_power,
    analyze_signal_threshold_sweep,
    analyze_missing_and_insufficient,
    analyze_venues_and_closers,
    analyze_holdout_baseline,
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


def test_compute_roc_auc_perfect_inverse_and_ties():
    """Verify ROC-AUC calculation including perfect, inverse, all ties, and mixed ties."""
    # 1. Perfect separation: AUC = 1.0
    assert compute_roc_auc([0.1, 0.2, 0.8, 0.9], [0, 0, 1, 1]) == 1.0

    # 2. Worst separation: AUC = 0.0
    assert compute_roc_auc([0.1, 0.2, 0.8, 0.9], [1, 1, 0, 0]) == 0.0

    # 3. All ties: scores all equal -> AUC = 0.5
    assert compute_roc_auc([0.5, 0.5, 0.5, 0.5], [0, 0, 1, 1]) == 0.5

    # 4. Mixed ties:
    # pairs: (0.1, 0), (0.5, 0), (0.5, 1), (0.9, 1)
    # Expected U = 3.5, AUC = 3.5 / 4 = 0.875
    assert compute_roc_auc([0.1, 0.5, 0.5, 0.9], [0, 0, 1, 1]) == 0.875

    # 5. Multiple ties in positive and negative
    # pairs: (1, 0), (1, 0), (1, 1), (2, 1)
    # ranks: 1->(1+2+3)/3=2.0; 2->4.0
    # pos_rank_sum = 2.0 + 4.0 = 6.0
    # U = 6.0 - 2*3/2 = 3.0
    # AUC = 3.0 / 4 = 0.75
    assert compute_roc_auc([1, 1, 1, 2], [0, 0, 1, 1]) == 0.75


def test_compute_roc_auc_edge_cases():
    """Edge cases: empty list, single class only."""
    assert compute_roc_auc([], []) is None
    assert compute_roc_auc([0.1, 0.2], [1, 1]) is None
    assert compute_roc_auc([0.1, 0.2], [0, 0]) is None
    assert compute_roc_auc([0.1], [1, 0]) is None


def test_delta_bucket():
    assert delta_bucket(None) == "open/none"
    assert delta_bucket(0) == "0 (same blk)"
    assert delta_bucket(1) == "1"
    assert delta_bucket(2) == "2-3"
    assert delta_bucket(3) == "2-3"
    assert delta_bucket(4) == "4-9"
    assert delta_bucket(9) == "4-9"
    assert delta_bucket(10) == ">=10"
    assert delta_bucket(50) == ">=10"


def test_synthetic_signal_load_join_and_tax_filter(tmp_path: Path):
    """
    Test synthetic signal directory:
      - Key quad matching (pool_cheap, pool_expensive, target_block, round(dt,3))
      - Order_id fallback matching
      - Unclosed (closing_block_number=None -> d=None)
      - Tax garbage exclusion (est_net_profit_usd >= 1000)
      - Unjoined signal accounting
    """
    run_dir = tmp_path / "run_test"
    run_dir.mkdir(parents=True, exist_ok=True)

    p_cheap = "0x1111111111111111111111111111111111111111"
    p_expen = "0x2222222222222222222222222222222222222222"

    # Reconcile lines
    recon_rows = [
        # Match 1: normal closed d=2
        {
            "pool_cheap": p_cheap,
            "pool_expensive": p_expen,
            "target_block": 100,
            "detected_at_utc": 1000.1234,
            "closing_block_number": 102,
            "closing_tx_from": "0xAAAA",
            "verdict": "OK",
        },
        # Match 2: unclosed d=None
        {
            "pool_cheap": p_cheap,
            "pool_expensive": p_expen,
            "target_block": 105,
            "detected_at_utc": 1010.5555,
            "closing_block_number": None,
            "closing_tx_from": None,
            "verdict": "UNCLOSED",
        },
        # Match 3: order_id fallback
        {
            "order_id": "fallback-order-1",
            "target_block": 110,
            "closing_block_number": 111,  # d=1
            "closing_tx_from": "0xBBBB",
            "verdict": "OK",
        },
        # Match 4: tax garbage row target
        {
            "pool_cheap": p_cheap,
            "pool_expensive": p_expen,
            "target_block": 120,
            "detected_at_utc": 1020.0000,
            "closing_block_number": 125,
            "closing_tx_from": "0xCCCC",
            "verdict": "OK",
        },
    ]
    with open(run_dir / "shadow_orders.live_reconcile.jsonl", "w", encoding="utf-8") as f:
        for r in recon_rows:
            f.write(json.dumps(r) + "\n")

    # Shadow orders lines
    so_rows = [
        # Normal match 1
        {
            "pool_cheap": p_cheap,
            "pool_expensive": p_expen,
            "target_block": 100,
            "detected_at_utc": 1000.1231,  # rounds to 1000.123
            "est_net_profit_usd": 0.50,
            "gap_bps": 4.5,
            "venue_cheap": "UniV3",
            "venue_expensive": "UniV2",
        },
        # Normal match 2 (unclosed)
        {
            "pool_cheap": p_cheap,
            "pool_expensive": p_expen,
            "target_block": 105,
            "detected_at_utc": 1010.5562,  # rounds to 1010.556
            "est_net_profit_usd": 1.20,
            "gap_bps": 6.0,
            "venue_cheap": "UniV3",
            "venue_expensive": "UniV2",
        },
        # Fallback match 3
        {
            "order_id": "fallback-order-1",
            "pool_cheap": p_cheap,
            "pool_expensive": p_expen,
            "target_block": 110,
            "detected_at_utc": 1015.000,
            "est_net_profit_usd": 2.00,
            "gap_bps": 10.0,
            "venue_cheap": "UniV3",
            "venue_expensive": "UniV2",
        },
        # Tax garbage row: est_net >= 1000
        {
            "pool_cheap": p_cheap,
            "pool_expensive": p_expen,
            "target_block": 120,
            "detected_at_utc": 1020.000,
            "est_net_profit_usd": 1500.00,  # TAX GARBAGE
            "gap_bps": 500.0,
            "venue_cheap": "UniV3",
            "venue_expensive": "UniV2",
        },
        # Unjoined row (no match in reconcile)
        {
            "pool_cheap": p_cheap,
            "pool_expensive": p_expen,
            "target_block": 999,
            "detected_at_utc": 9999.000,
            "est_net_profit_usd": 0.10,
            "gap_bps": 2.0,
            "venue_cheap": "UniV3",
            "venue_expensive": "UniV2",
        },
    ]
    with open(run_dir / "shadow_orders.jsonl", "w", encoding="utf-8") as f:
        for r in so_rows:
            f.write(json.dumps(r) + "\n")

    runs = find_signal_runs([tmp_path])
    assert len(runs) == 1

    valid_signals, summaries = load_and_join_signal_runs(runs)
    assert len(summaries) == 1
    s0 = summaries[0]
    assert s0["so_count"] == 5
    assert s0["joined"] == 4
    assert s0["unjoined"] == 1
    assert s0["tax_garbage"] == 1
    assert s0["valid_count"] == 3

    assert len(valid_signals) == 3

    # Check d values
    d_vals = {s["target_block"]: s["d"] for s in valid_signals}
    assert d_vals[100] == 2
    assert d_vals[105] is None  # unclosed
    assert d_vals[110] == 1


def test_fold_signals_to_events():
    """
    Test sibling signal folding:
      - Multiple signals in same block for same pair fold to 1 event.
      - d = min(d), est_net = max(est), signals_count = N.
    """
    p_a = "0x1111"
    p_b = "0x2222"
    pair_k = make_pair_key(p_a, p_b)

    sigs = [
        # Sibling 1 of Block 100: d=3, est=1.5
        {
            "target_block": 100,
            "pair_key": pair_k,
            "pool_cheap": p_a,
            "pool_expensive": p_b,
            "d": 3,
            "closing_block_number": 103,
            "closing_tx_from": "0xcloserA",
            "est_net_profit_usd": 1.5,
            "gap_bps": 5.0,
            "detected_at_utc": 100.1,
            "run_dir": "run1",
            "venues": "A/B",
            "venue_cheap": "A",
            "venue_expensive": "B",
        },
        # Sibling 2 of Block 100: d=1 (earlier close), est=2.5
        {
            "target_block": 100,
            "pair_key": pair_k,
            "pool_cheap": p_a,
            "pool_expensive": p_b,
            "d": 1,
            "closing_block_number": 101,
            "closing_tx_from": "0xcloserB",
            "est_net_profit_usd": 2.5,
            "gap_bps": 8.0,
            "detected_at_utc": 100.2,
            "run_dir": "run1",
            "venues": "A/B",
            "venue_cheap": "A",
            "venue_expensive": "B",
        },
        # Event in Block 200: all unclosed (d=None)
        {
            "target_block": 200,
            "pair_key": pair_k,
            "pool_cheap": p_a,
            "pool_expensive": p_b,
            "d": None,
            "closing_block_number": None,
            "closing_tx_from": "",
            "est_net_profit_usd": 0.8,
            "gap_bps": 3.0,
            "detected_at_utc": 200.0,
            "run_dir": "run1",
            "venues": "A/B",
            "venue_cheap": "A",
            "venue_expensive": "B",
        },
    ]

    events = fold_signals_to_events(sigs)
    assert len(events) == 2

    ev100 = next(e for e in events if e["target_block"] == 100)
    assert ev100["d"] == 1  # min(3, 1)
    assert ev100["est_net_profit_usd"] == 2.5  # max(1.5, 2.5)
    assert ev100["gap_bps"] == 8.0
    assert ev100["signals_count"] == 2
    assert ev100["closing_tx_from"] == "0xcloserB"

    ev200 = next(e for e in events if e["target_block"] == 200)
    assert ev200["d"] is None
    assert ev200["est_net_profit_usd"] == 0.8
    assert ev200["signals_count"] == 1


def test_signal_threshold_sweep_and_predictive_power():
    """Verify predictive power AUC calculation and threshold sweep on synthetic events."""
    p_good = "0xgood"
    p_bad = "0xbad"
    p_peer = "0xpeer"

    # Persistence table
    table = {
        make_pair_key(p_good, p_peer): {
            "close_le1_frac": 0.05,
            "duration_p50": 500.0,
            "duration_p25": 100.0,
            "p_alive_end_of_plus3": 0.90,
            "insufficient": False,
        },
        make_pair_key(p_bad, p_peer): {
            "close_le1_frac": 0.80,
            "duration_p50": 2.0,
            "duration_p25": 1.0,
            "p_alive_end_of_plus3": 0.10,
            "insufficient": False,
        },
    }

    # Synthetic events:
    # Good pairs survive long: d=4
    # Bad pairs closed fast: d=1
    events = [
        {"target_block": 1, "pool_cheap": p_good, "pool_expensive": p_peer, "d": 4, "est_net_profit_usd": 10.0},
        {"target_block": 2, "pool_cheap": p_good, "pool_expensive": p_peer, "d": None, "est_net_profit_usd": 12.0},
        {"target_block": 3, "pool_cheap": p_bad, "pool_expensive": p_peer, "d": 1, "est_net_profit_usd": 5.0},
        {"target_block": 4, "pool_cheap": p_bad, "pool_expensive": p_peer, "d": 0, "est_net_profit_usd": 6.0},
    ]

    pred = analyze_signal_predictive_power(events, table)
    # Check AUC
    metrics_by_name = {m["metric"]: m for m in pred["auc_metrics"]}
    # close_le1_frac (inv) should have perfect AUC = 1.0
    assert metrics_by_name["close_le1_frac (inv: 1 - frac)"]["auc_inc_open"] == 1.0
    assert metrics_by_name["duration_p50"]["auc_inc_open"] == 1.0

    # Threshold sweep: at max_le1 <= 0.10, only p_good should pass
    sweep = analyze_signal_threshold_sweep(events, table, thresholds=[0.10, 0.90])
    s010 = next(r for r in sweep if r["threshold"] == 0.10)
    assert s010["kept_events"] == 2
    assert s010["blocked_events"] == 2
    assert s010["opp_retention_rate"] == 100.0  # kept both positive events
    assert s010["profit_leakage_rate"] == 0.0  # lost none of positive profit


def test_holdout_baseline():
    """Verify chronological split and empirical baseline estimation."""
    p_a = "0xAAAA"
    p_b = "0xBBBB"
    pair_k = make_pair_key(p_a, p_b)

    signals = [
        # 6 training signals (min_dt 1 to 6)
        {"detected_at_utc": 1.0, "target_block": 10, "pair_key": pair_k, "pool_cheap": p_a, "pool_expensive": p_b, "d": 1, "est_net_profit_usd": 1.0},
        {"detected_at_utc": 2.0, "target_block": 11, "pair_key": pair_k, "pool_cheap": p_a, "pool_expensive": p_b, "d": 1, "est_net_profit_usd": 1.0},
        {"detected_at_utc": 3.0, "target_block": 12, "pair_key": pair_k, "pool_cheap": p_a, "pool_expensive": p_b, "d": 1, "est_net_profit_usd": 1.0},
        {"detected_at_utc": 4.0, "target_block": 13, "pair_key": pair_k, "pool_cheap": p_a, "pool_expensive": p_b, "d": 4, "est_net_profit_usd": 1.0},
        {"detected_at_utc": 5.0, "target_block": 14, "pair_key": pair_k, "pool_cheap": p_a, "pool_expensive": p_b, "d": 4, "est_net_profit_usd": 1.0},
        {"detected_at_utc": 6.0, "target_block": 15, "pair_key": pair_k, "pool_cheap": p_a, "pool_expensive": p_b, "d": 4, "est_net_profit_usd": 1.0},
        # 4 testing signals (min_dt 7 to 10)
        {"detected_at_utc": 7.0, "target_block": 20, "pair_key": pair_k, "pool_cheap": p_a, "pool_expensive": p_b, "d": 1, "est_net_profit_usd": 1.0, "gap_bps": 1.0, "venues": "A/B", "venue_cheap": "A", "venue_expensive": "B"},
        {"detected_at_utc": 8.0, "target_block": 21, "pair_key": pair_k, "pool_cheap": p_a, "pool_expensive": p_b, "d": 5, "est_net_profit_usd": 1.0, "gap_bps": 1.0, "venues": "A/B", "venue_cheap": "A", "venue_expensive": "B"},
        {"detected_at_utc": 9.0, "target_block": 22, "pair_key": "0xUNSEEN:0xPEER", "pool_cheap": "0xUNSEEN", "pool_expensive": "0xPEER", "d": 5, "est_net_profit_usd": 1.0, "gap_bps": 1.0, "venues": "A/B", "venue_cheap": "A", "venue_expensive": "B"},
        {"detected_at_utc": 10.0, "target_block": 23, "pair_key": "0xUNSEEN:0xPEER", "pool_cheap": "0xUNSEEN", "pool_expensive": "0xPEER", "d": 1, "est_net_profit_usd": 1.0, "gap_bps": 1.0, "venues": "A/B", "venue_cheap": "A", "venue_expensive": "B"},
    ]

    hb = analyze_holdout_baseline(signals, table={}, split_ratio=0.6)
    assert hb["train_signals_count"] == 6
    assert hb["test_signals_count"] == 4
    assert hb["test_events_count"] == 4
    # The pair 0xUNSEEN:0xPEER was not seen in training -> 2 unseen test events
    assert hb["unseen_pairs_count"] == 2
    assert hb["unseen_pairs_pct"] == 50.0


def test_cli_signal_dirs_e2e(tmp_path: Path):
    """Test full CLI pipeline with --signal-dirs and synthetic runs."""
    run_dir = tmp_path / "runs" / "test_run_1"
    run_dir.mkdir(parents=True, exist_ok=True)

    pa = "0x1111"
    pb = "0x2222"

    table_data = {
        make_pair_key(pa, pb): {
            "close_le1_frac": 0.10,
            "duration_p50": 100.0,
            "insufficient": False,
        }
    }
    table_file = tmp_path / "pair_persistence_test.json"
    table_file.write_text(json.dumps(table_data), encoding="utf-8")

    recon_data = [
        {"pool_cheap": pa, "pool_expensive": pb, "target_block": 500, "detected_at_utc": 100.123, "closing_block_number": 505, "closing_tx_from": "0xCLOSER", "verdict": "OK"},
    ]
    (run_dir / "shadow_orders.live_reconcile.jsonl").write_text("\n".join(json.dumps(x) for x in recon_data) + "\n", encoding="utf-8")

    so_data = [
        {"pool_cheap": pa, "pool_expensive": pb, "target_block": 500, "detected_at_utc": 100.123, "est_net_profit_usd": 2.50, "gap_bps": 5.0, "venue_cheap": "V3", "venue_expensive": "V2"},
    ]
    (run_dir / "shadow_orders.jsonl").write_text("\n".join(json.dumps(x) for x in so_data) + "\n", encoding="utf-8")

    out_md = tmp_path / "signal_out.md"
    out_json = tmp_path / "signal_out.json"

    ret = main([
        "--table", str(table_file),
        "--signal-dirs", str(tmp_path / "runs"),
        "--out-md", str(out_md),
        "--out-json", str(out_json),
    ])
    assert ret == 0
    assert out_md.is_file()
    assert out_json.is_file()

    md_text = out_md.read_text(encoding="utf-8")
    assert "影子信号持久性表预测力检验报告" in md_text
    assert "test_run_1" in md_text

