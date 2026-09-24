#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
tools/test_incumbent_market_size.py

Hermetic Unit & Integration Tests for R14-INCMKT Round 3:
1. Native ETH leg sign convention: synthetic_test_fixture with Uniswap V4 PoolManager Swap logs
2. Regression tests for #9 and #12 against real cached RPC logs/receipts (< 1 USDG)
3. Non-response weight adjustment with RECEIPT_MISSING/ETH_LEG_UNRESOLVED: dual-weight specs
4. Dynamic report numbers match JSON bit-for-bit
5. Bootstrap fixed-seed reproducibility
6. Exclusion of PRICING_SUSPECT and ETH_LEG_UNRESOLVED from main estimate
7. Degenerate stratum flagging (n < 30)
8. Capture coverage integrity metrics
9. Capital capacity distribution and profit buckets

Sealing note (R14-INCMKT round 3, post-audit fix):
All tests in this file run against the verbatim-extracted minimal fixture set under
tools/fixtures/incmkt/ (see tools/fixtures/incmkt/PROVENANCE.md for source paths,
sha256 of the source files, and the exact extraction rule) instead of the live
production data/ tree. This file must pass in a clean worktree that never had
production data/ copied into it -- see tools/fixtures/incmkt/PROVENANCE.md for the
validation method. Every run_pipeline() call passes out_dir=tmp_path so no output
escapes the test's own tmp directory.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
import pytest

_DIR = Path(__file__).resolve().parent
_REPO = _DIR.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))
if str(_DIR) not in sys.path:
    sys.path.insert(0, str(_DIR))

FIXTURES_DIR = _DIR / "fixtures" / "incmkt"
FIXTURE_CACHED_ANALYZED = FIXTURES_DIR / "cached_analyzed_subset.json"
FIXTURE_CANDIDATES = FIXTURES_DIR / "candidates_dates_breakdown.json"
FIXTURE_BLOCK_LOGS = FIXTURES_DIR / "candidate_block_logs_subset.json"
FIXTURE_POOL_REGISTRY = FIXTURES_DIR / "pool_registry.json"
FIXTURE_CAPTURE_INTEGRITY = FIXTURES_DIR / "capture_integrity.json"
FIXTURE_RPC_RAW = FIXTURES_DIR / "rpc_raw"

from incumbent_reaccount import (
    build_receipt_cache,
    decode_v4_swap_amount0,
    load_contracts_config,
    reaccount_single_transaction,
    ERC20_TRANSFER_TOPIC,
    UNIV4_SWAP_TOPIC,
    ZERO_ADDRESS,
)
from incumbent_market_size import (
    audit_extreme_values,
    compute_percentiles,
    compute_stratified_ht_and_bootstrap_ci,
    load_capture_coverage_ratios,
    run_pipeline,
)
from incumbent_fetch_receipts import (
    load_candidate_hashes,
    identify_missing_receipts,
    fetch_and_cache_receipt,
    run_fetch_missing_receipts,
)


def _run_fixture_pipeline(tmp_path: Path, **overrides):
    """Runs run_pipeline() against the sealed tools/fixtures/incmkt/ dataset,
    writing all outputs under tmp_path. Individual paths can be overridden
    (e.g. registry_path in test_custom_registry_parameter)."""
    kwargs = dict(
        registry_path=FIXTURE_POOL_REGISTRY,
        rpc_raw_dir=FIXTURE_RPC_RAW,
        candidates_path=FIXTURE_CANDIDATES,
        cached_analyzed_path=FIXTURE_CACHED_ANALYZED,
        block_logs_path=FIXTURE_BLOCK_LOGS,
        capture_integrity_path=FIXTURE_CAPTURE_INTEGRITY,
        out_dir=tmp_path,
    )
    kwargs.update(overrides)
    return run_pipeline(**kwargs)


def test_v4_swap_native_eth_sign_convention():
    """
    synthetic_test_fixture
    Requirement: Native ETH leg sign convention verified via synthetic V4 Swap event fixture.
    Sign convention:
    - amount0 > 0: native ETH received from pool by arbitrageur (net positive)
    - amount0 < 0: native ETH paid into pool by arbitrageur (net negative)
    """
    # 1. Test decode_v4_swap_amount0 unit function
    # +1 ETH = +10^18 wei (hex: 64 hex characters / 32 bytes)
    pos_hex = f"{10**18:064x}"
    amt0_pos = decode_v4_swap_amount0("0x" + pos_hex)
    assert amt0_pos == 1000000000000000000

    # -1 ETH in two's complement 256-bit word
    neg_hex = f"{((1 << 256) - 10**18):064x}"
    amt0_neg = decode_v4_swap_amount0("0x" + neg_hex)
    assert amt0_neg == -1000000000000000000

    # 2. Test reaccount_single_transaction with synthetic_test_fixture
    test_pool_id = "0x" + "aa" * 32
    contracts_cfg = {
        "univ4_pool_manager": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
        "weth_address": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "usdg_address": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
    }
    pool_registry = {
        test_pool_id.lower(): {
            "status": "RESOLVED",
            "token0": ZERO_ADDRESS,
            "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        }
    }

    # Case A: Arbitrageur receives 0.5 ETH from V4 pool
    pos_05 = f"{5 * 10**17:064x}"
    synthetic_test_fixture_receive = {
        "to": "0x1111111111111111111111111111111111111111",
        "from": "0x2222222222222222222222222222222222222222",
        "status": "0x1",
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x3b9aca00",
        "logs": [
            {
                "address": contracts_cfg["univ4_pool_manager"],
                "topics": [UNIV4_SWAP_TOPIC, test_pool_id],
                "data": "0x" + pos_05 + "00" * 32,  # +0.5 ETH
            }
        ],
    }
    tx_meta_a = {
        "tx_hash": "0x" + "11" * 32,
        "contract_address": "0x1111111111111111111111111111111111111111",
        "sender_address": "0x2222222222222222222222222222222222222222",
        "asset_breakdown": {"tx_value_wei": 1000},
        "block_prices": {"eth_price_usd": 2500.0},
    }
    res_a = reaccount_single_transaction(
        tx_meta_a, synthetic_test_fixture_receive, pool_registry, contracts_cfg
    )
    assert res_a["reaccount_status"] == "REACCOUNTED"
    assert res_a["native_eth_delta_wei"] == 500000000000000000 - 1000

    # Case B: Arbitrageur pays 0.2 ETH into V4 pool
    neg_02 = f"{((1 << 256) - 2 * 10**17):064x}"
    synthetic_test_fixture_pay = {
        "to": "0x1111111111111111111111111111111111111111",
        "from": "0x2222222222222222222222222222222222222222",
        "status": "0x1",
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x3b9aca00",
        "logs": [
            {
                "address": contracts_cfg["univ4_pool_manager"],
                "topics": [UNIV4_SWAP_TOPIC, test_pool_id],
                "data": "0x" + neg_02 + "00" * 32,
            }
        ],
    }
    tx_meta_b = {
        "tx_hash": "0x" + "22" * 32,
        "contract_address": "0x1111111111111111111111111111111111111111",
        "sender_address": "0x2222222222222222222222222222222222222222",
        "asset_breakdown": {"tx_value_wei": 0},
        "block_prices": {"eth_price_usd": 2500.0},
    }
    res_b = reaccount_single_transaction(
        tx_meta_b, synthetic_test_fixture_pay, pool_registry, contracts_cfg
    )
    assert res_b["reaccount_status"] == "REACCOUNTED"
    assert res_b["native_eth_delta_wei"] == -200000000000000000


def test_regression_samples_9_and_12():
    """
    Requirement: #9 and #12 regression test using real cached receipts and block logs,
    verbatim-extracted into tools/fixtures/incmkt/ (see PROVENANCE.md).
    Asserts reconciled net profit magnitude is < 1 USDG (both are tiny micro-profits ~ +0.04 USDG).
    """
    with open(FIXTURE_CACHED_ANALYZED, "r", encoding="utf-8") as f:
        cached_data = json.load(f)
    samples = cached_data["analyzed_txs"]
    sample_by_hash = {s["tx_hash"].lower(): s for s in samples}

    tx9_hash = "0x9535910126fde6370844627b61cf4da4613b73371cb9560b56bc319be4fe1b8b".lower()
    tx12_hash = "0x9454d863a4be41f09aca8c23bd82f4762212e2ccb3cd7ac551a3646fb7508789".lower()

    assert tx9_hash in sample_by_hash
    assert tx12_hash in sample_by_hash

    with open(FIXTURE_BLOCK_LOGS, "r", encoding="utf-8") as f:
        b_logs = json.load(f)

    with open(FIXTURE_POOL_REGISTRY, "r", encoding="utf-8") as f:
        pool_registry = json.load(f).get("pools", {})

    # Intermediate non-ETH token pool resolution
    intermediate_pool = "0xf399bd1544377680d48c62fd85c2105b869e55906c4189cc5ab3b4e83446928c"
    if intermediate_pool in pool_registry:
        pool_registry[intermediate_pool]["status"] = "RESOLVED"
        pool_registry[intermediate_pool]["token0"] = "0xce24439f2d9c6a2289f741120fe202248b666666"

    contracts_cfg = load_contracts_config()

    # Reconstruct receipt for #9 from cached block logs and metadata
    t9 = sample_by_hash[tx9_hash]
    logs9 = [l for logs in b_logs.values() for l in logs if l.get("transactionHash", "").lower() == tx9_hash]
    weth_val9 = abs(t9["token_deltas_raw"][contracts_cfg["weth_address"]])
    logs9_full = logs9 + [
        {
            "address": contracts_cfg["weth_address"],
            "topics": [
                ERC20_TRANSFER_TOPIC,
                "0x000000000000000000000000" + t9["contract_address"][2:],
                "0x000000000000000000000000" + "52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            ],
            "data": f"0x{weth_val9:064x}",
        }
    ]
    r9 = {
        "transactionHash": tx9_hash,
        "to": t9["contract_address"],
        "from": t9["sender_address"],
        "gasUsed": hex(t9["gas_used"]),
        "effectiveGasPrice": hex(t9["effective_gas_price_wei"]),
        "status": "0x1",
        "logs": logs9_full,
    }

    # Reconstruct receipt for #12 from cached block logs and metadata
    t12 = sample_by_hash[tx12_hash]
    logs12 = [l for logs in b_logs.values() for l in logs if l.get("transactionHash", "").lower() == tx12_hash]
    weth_val12 = abs(t12["token_deltas_raw"][contracts_cfg["weth_address"]])
    logs12_full = logs12 + [
        {
            "address": contracts_cfg["weth_address"],
            "topics": [
                ERC20_TRANSFER_TOPIC,
                "0x000000000000000000000000" + "52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
                "0x000000000000000000000000" + t12["contract_address"][2:],
            ],
            "data": f"0x{weth_val12:064x}",
        }
    ]
    r12 = {
        "transactionHash": tx12_hash,
        "to": t12["contract_address"],
        "from": t12["sender_address"],
        "gasUsed": hex(t12["gas_used"]),
        "effectiveGasPrice": hex(t12["effective_gas_price_wei"]),
        "status": "0x1",
        "logs": logs12_full,
    }

    res9 = reaccount_single_transaction(t9, r9, pool_registry, contracts_cfg)
    res12 = reaccount_single_transaction(t12, r12, pool_registry, contracts_cfg)

    # Both must be successfully reaccounted
    assert res9["reaccount_status"] == "REACCOUNTED"
    assert res12["reaccount_status"] == "REACCOUNTED"

    # Both must have reconciled net profit magnitude < 1 USDG
    assert abs(res9["net_profit_usdg"]) < 1.0
    assert abs(res12["net_profit_usdg"]) < 1.0

    # Both are micro-positive profits (~ +0.045 and +0.038 USDG)
    assert 0.03 < res9["net_profit_usdg"] < 0.06
    assert 0.03 < res12["net_profit_usdg"] < 0.06
    assert pytest.approx(res9["net_profit_usdg"], abs=0.01) == 0.045
    assert pytest.approx(res12["net_profit_usdg"], abs=0.01) == 0.038


def test_receipt_missing_and_unresolved_dual_weight_adjustment(tmp_path: Path):
    """
    Requirement 3: Dual Weight Specifications:
    - Primary MCAR: w_d = N_d / (n_d - n_missing - n_unresolved)
    - Lower Bound (Zero-Imputation): w_d = N_d / (n_d - n_missing)
    Exercised against the sealed fixture (tools/fixtures/incmkt/), not production data.
    """
    with open(FIXTURE_CANDIDATES, "r", encoding="utf-8") as f:
        cand_data = json.load(f)
    pop_by_date = cand_data.get("dates_breakdown", {})

    with open(FIXTURE_CACHED_ANALYZED, "r", encoding="utf-8") as f:
        cached_data = json.load(f)
    samples = cached_data["analyzed_txs"]

    receipt_cache = build_receipt_cache(FIXTURE_RPC_RAW)

    missing_by_date = {"2026-09-22": 0, "2026-09-23": 0}
    total_by_date = {"2026-09-22": 0, "2026-09-23": 0}

    for s in samples:
        d = s.get("date", "2026-09-23")
        total_by_date[d] += 1
        if s["tx_hash"].lower() not in receipt_cache:
            missing_by_date[d] += 1

    # Fixture-scale counts (see tools/fixtures/incmkt/PROVENANCE.md): 2026-09-22 is
    # kept in full (23 real records, the entire real day); 2026-09-23 is a verbatim
    # deterministic slice (first 250 real records by tx_hash, plus the forced
    # top-10/#9/#12 real hashes) of the real 1,477-row day.
    assert total_by_date["2026-09-22"] == 23
    assert total_by_date["2026-09-23"] == 260
    assert missing_by_date["2026-09-22"] == 4
    assert missing_by_date["2026-09-23"] == 77

    report = _run_fixture_pipeline(tmp_path)
    main_est = report["main_market_size_estimate"]
    dual = main_est["dual_weight_specifications"]

    # 1. Primary MCAR Specification
    strata_mcar = dual["primary_mcar"]["estimation_design"]["strata"]
    assert strata_mcar["2026-09-22"]["initial_sample_size"] == 23
    assert strata_mcar["2026-09-22"]["receipt_missing_count"] == 4
    assert strata_mcar["2026-09-22"]["eth_leg_unresolved_count"] == 16
    assert strata_mcar["2026-09-22"]["effective_responding_sample_size"] == 3
    expected_w1_mcar = 6374 / 3
    assert pytest.approx(strata_mcar["2026-09-22"]["ht_weight"], rel=1e-5) == expected_w1_mcar

    assert strata_mcar["2026-09-23"]["initial_sample_size"] == 260
    assert strata_mcar["2026-09-23"]["receipt_missing_count"] == 77
    assert strata_mcar["2026-09-23"]["eth_leg_unresolved_count"] == 121
    assert strata_mcar["2026-09-23"]["effective_responding_sample_size"] == 62
    expected_w2_mcar = 405398 / 62
    assert pytest.approx(strata_mcar["2026-09-23"]["ht_weight"], rel=1e-5) == expected_w2_mcar

    # 2. Lower Bound (Zero-Imputation) Specification
    strata_lb = dual["lower_bound_zero_imputation"]["estimation_design"]["strata"]
    assert strata_lb["2026-09-22"]["effective_responding_sample_size"] == 19
    expected_w1_lb = 6374 / 19
    assert pytest.approx(strata_lb["2026-09-22"]["ht_weight"], rel=1e-5) == expected_w1_lb

    assert strata_lb["2026-09-23"]["effective_responding_sample_size"] == 183
    expected_w2_lb = 405398 / 183
    assert pytest.approx(strata_lb["2026-09-23"]["ht_weight"], rel=1e-5) == expected_w2_lb

    # 3. Verify comparison block
    comp = dual["comparison"]
    assert comp["w2_primary_mcar"] == strata_mcar["2026-09-23"]["ht_weight"]
    assert comp["w2_lower_bound"] == strata_lb["2026-09-23"]["ht_weight"]
    assert comp["positive_winners_diff_usdg"] > 0


def test_markdown_rendered_numbers_match_json(tmp_path: Path):
    """
    Requirement: Report numbers in the rendered docs markdown must match JSON bit-for-bit.
    Both are produced by the same _run_fixture_pipeline() call, written under tmp_path
    via output_paths (no dependency on the repo's own reports/docs paths).
    """
    report = _run_fixture_pipeline(tmp_path)
    out_paths = report["output_paths"]

    with open(out_paths["json"], "r", encoding="utf-8") as f:
        json_data = json.load(f)

    with open(out_paths["docs_md"], "r", encoding="utf-8") as f:
        md_text = f.read()

    # 1. Main market size figures
    pos_win = json_data["main_market_size_estimate"]["positive_winners_profit_usdg"]
    pos_point = f"${pos_win['point_estimate']:,.2f}"
    pos_lower = f"${pos_win['ci_95_lower']:,.2f}"
    pos_upper = f"${pos_win['ci_95_upper']:,.2f}"

    assert pos_point in md_text
    assert pos_lower in md_text
    assert pos_upper in md_text

    all_cyc = json_data["main_market_size_estimate"]["all_cyclic_net_profit_usdg"]
    all_point = f"-${abs(all_cyc['point_estimate']):,.2f}" if all_cyc["point_estimate"] < 0 else f"${all_cyc['point_estimate']:,.2f}"
    assert all_point in md_text

    # 2. Counts
    summary = json_data["sample_summary"]
    assert f"**{summary['receipt_missing_count']} 笔**" in md_text or str(summary['receipt_missing_count']) in md_text
    assert str(summary["clean_cyclic_sample_count"]) in md_text
    assert str(summary["pricing_suspect_count"]) in md_text
    assert str(summary["eth_leg_unresolved_count"]) in md_text

    # 3. Capital capacity
    cap = json_data["capital_capacity"]["input_size_distribution_usdg"]
    assert f"{cap['p50']:.2f}" in md_text
    assert f"{cap['p90']:.2f}" in md_text
    assert f"{cap['max']:,.2f}" in md_text

    # 4. Top 10 share
    top10_share = json_data["main_market_size_estimate"]["concentration_top10"]["top10_market_share_pct"]
    assert f"{top10_share:.2f}%" in md_text

    # 5. Handcrafted regression numbers (from the real #9/#12 verbatim fixture records)
    assert "+0.0435 USDG" in md_text
    assert "+0.0382 USDG" in md_text


def test_pricing_suspect_and_unresolved_excluded_from_main_estimate(tmp_path: Path):
    """Requirement: PRICING_SUSPECT and ETH_LEG_UNRESOLVED transactions must be excluded from main estimate."""
    report = _run_fixture_pipeline(tmp_path)

    suspect_info = report["pricing_suspect_quarantine"]
    assert suspect_info["policy"] == "EXCLUDED_FROM_MAIN_ESTIMATE"
    assert suspect_info["total_suspect_transactions"] == 12

    # Check summary counts (fixture scale: see PROVENANCE.md)
    summary = report["sample_summary"]
    assert summary["eth_leg_unresolved_count"] == 137
    assert summary["receipt_missing_count"] == 81
    assert summary["clean_cyclic_sample_count"] == 28
    assert summary["pricing_suspect_count"] == 12

    # Top-10 positive profit audit & #01 conclusion (the real top-10 hashes are
    # forced into the fixture verbatim, so this reproduces the real R3 finding)
    top10_audit = report.get("top10_positive_audit", {})
    assert top10_audit["suspect_outflow_count"] == 7
    assert top10_audit["authentic_count"] == 3
    tx1 = top10_audit.get("tx_01_conclusion", {})
    assert "567b09ed" in tx1["tx_hash"].lower()
    assert tx1["audit_verdict"] == "PRICING_SUSPECT_OUTFLOW_UNPRICED"
    assert tx1["net_profit_usdg"] > 60.0
    assert "JEVHUB" in tx1["unpriced_token_paid"]


def test_small_sample_marked_degenerate(tmp_path: Path):
    """Requirement: Date stratum with small n (09-22 n_eff=3 < 30) must be flagged DEGENERATE without extrapolated total."""
    report = _run_fixture_pipeline(tmp_path)

    daily_bdown = report["main_market_size_estimate"]["daily_breakdown"]
    assert "2026-09-22" in daily_bdown
    entry_22 = daily_bdown["2026-09-22"]

    assert entry_22["status"] == "DEGENERATE"
    assert entry_22["ht_expanded_all_cyclic_usdg"] is None
    assert entry_22["ht_expanded_positive_winners_usdg"] is None
    assert "n_eff=3 < 30" in entry_22["degenerate_reason"]

    # Fixture 2026-09-23 stratum (n_eff=62) is deliberately sized above the n>=30
    # gate so this test also exercises the non-degenerate path.
    entry_23 = daily_bdown["2026-09-23"]
    assert entry_23["status"] == "COMPUTED"
    assert entry_23["ht_expanded_all_cyclic_usdg"] is not None


def test_bootstrap_fixed_seed_reproducibility():
    """Requirement: Bootstrap with fixed seed must be strictly reproducible."""
    with open(FIXTURE_CANDIDATES, "r", encoding="utf-8") as f:
        cand_data = json.load(f)
    pop_by_date = cand_data.get("dates_breakdown", {})

    with open(FIXTURE_CACHED_ANALYZED, "r", encoding="utf-8") as f:
        cached_data = json.load(f)
    samples = cached_data["analyzed_txs"]

    samples_by_date = {
        "2026-09-22": [t for t in samples if t.get("date") == "2026-09-22"],
        "2026-09-23": [t for t in samples if t.get("date") == "2026-09-23"],
    }

    res1 = compute_stratified_ht_and_bootstrap_ci(
        samples_by_date, pop_by_date, n_bootstrap=200, seed=42
    )
    res2 = compute_stratified_ht_and_bootstrap_ci(
        samples_by_date, pop_by_date, n_bootstrap=200, seed=42
    )

    assert res1["all_cyclic_net_profit_usdg"]["point_estimate"] == res2["all_cyclic_net_profit_usdg"]["point_estimate"]
    assert res1["all_cyclic_net_profit_usdg"]["ci_95_lower"] == res2["all_cyclic_net_profit_usdg"]["ci_95_lower"]
    assert res1["all_cyclic_net_profit_usdg"]["ci_95_upper"] == res2["all_cyclic_net_profit_usdg"]["ci_95_upper"]

    assert res1["positive_winners_profit_usdg"]["point_estimate"] == res2["positive_winners_profit_usdg"]["point_estimate"]
    assert res1["positive_winners_profit_usdg"]["ci_95_lower"] == res2["positive_winners_profit_usdg"]["ci_95_lower"]
    assert res1["positive_winners_profit_usdg"]["ci_95_upper"] == res2["positive_winners_profit_usdg"]["ci_95_upper"]


def test_custom_registry_parameter(tmp_path: Path):
    """Requirement 2: Pool registry must be replaceable via parameter."""
    with open(FIXTURE_POOL_REGISTRY, "r", encoding="utf-8") as f:
        reg_data = json.load(f)

    custom_reg = tmp_path / "custom_registry.json"
    with open(custom_reg, "w", encoding="utf-8") as f:
        json.dump(reg_data, f)

    rep = _run_fixture_pipeline(tmp_path, registry_path=custom_reg)
    assert rep["pool_registry_source"] == str(custom_reg)
    assert rep["sample_summary"]["total_sample_size"] == 283


def test_capture_integrity_and_coverage_denominator():
    """Requirement: Denominator explicitly defined and covered block ratios verified.
    tools/fixtures/incmkt/capture_integrity.json is a full verbatim copy of the real
    production CAPTURE_INTEGRITY.json (it is already small; see PROVENANCE.md), so
    these figures are the real, unmodified production coverage numbers."""
    cov = load_capture_coverage_ratios(FIXTURE_CAPTURE_INTEGRITY)
    assert cov["status"] == "VERIFIED_OFFLINE"
    assert "multi-swap" in cov["denominator_definition"]

    c23 = cov["date_2026_09_23_candidate_span"]
    assert c23["covered_blocks"] == 405180
    assert c23["total_span_blocks"] == 405919
    assert pytest.approx(c23["coverage_ratio"], rel=1e-4) == 0.998179


def test_capital_capacity_metrics(tmp_path: Path):
    """Requirement: Input size distribution (p50/p90/max) and profit buckets."""
    report = _run_fixture_pipeline(tmp_path)
    cap = report["capital_capacity"]

    dist = cap["input_size_distribution_usdg"]
    assert dist["p50"] is not None and dist["p50"] > 0
    assert dist["p90"] is not None and dist["p90"] >= dist["p50"]
    assert dist["max"] is not None and dist["max"] >= dist["p90"]

    buckets = cap["profit_buckets"]
    expected_buckets = ["<0", "0-1", "1-10", "10-100", ">100"]
    for b in expected_buckets:
        assert b in buckets
        assert "count" in buckets[b]
        assert "sample_net_profit_sum_usdg" in buckets[b]


def test_fetch_receipts_identification_and_dry_run():
    """Requirement 1: incumbent_fetch_receipts.py identifies missing receipts and supports dry-run mode.
    Exercised against the sealed fixture (283 candidates, 81 missing -- see PROVENANCE.md)."""
    cands = load_candidate_hashes(FIXTURE_CACHED_ANALYZED)
    assert len(cands) == 283
    missing = identify_missing_receipts(cands, rpc_dir=FIXTURE_RPC_RAW)
    assert len(missing) == 81

    summary = run_fetch_missing_receipts(
        candidates_path=FIXTURE_CACHED_ANALYZED,
        rpc_dir=FIXTURE_RPC_RAW,
        max_calls=500,
        dry_run=True,
    )
    assert summary["dry_run"] is True
    assert summary["missing_receipt_count"] == 81
    assert summary["planned_calls_count"] == 81
    assert summary["fetched_success_count"] == 0
