# TEST_FIXTURE_ONLY
"""
tools/test_exec_capacity_sweep.py: Hermetic unit and regression tests for R14-CAPSWEEP.

Strictly adheres to Anti-Fabrication Principles and SPEC.md:
1. Zero network requests, zero live RPC, zero external dependencies.
2. Mock client returns formula-driven profit curves and reverts.
3. Tests candidate deduplication into opportunity clusters and duplicates accounting.
4. Tests geometric scale gradient (8 tiers) and boundary expansion (2 tiers).
5. Tests hard RPC budget enforcement and truncation with BUDGET_EXHAUSTED.
6. Tests max_profitable_size and bracketed interval (no fake interpolation).
7. Tests FCFS race model docking with WIN / TIE_UNCERTAIN / LOSE / UNMATCHED.
8. Tests degenerate daily extrapolation (n=1 < 3 -> DEGENERATE, zero numeric value).
9. Tests dynamic conclusion assembly and verdict flipping.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional
import pytest

ROOT = Path(__file__).resolve().parent.parent

from tools.exec_capacity_sweep import (
    BASE_SCALE_MULTIPLIERS,
    EVIDENCE_LEVEL,
    CapacityBudgetedRpcClient,
    assemble_capacity_conclusion,
    compute_max_profitable_interval,
    compute_sample_capacity,
    deduplicate_candidates,
    determine_capacity_verdict,
    dock_fcfs_race_model,
    evaluate_race_by_scenario,
    run_capacity_sweep,
    sweep_cluster_capacity,
)
from tools.exec_verify_candidates import (
    EXECUTE_ARB_SELECTOR,
    PROBE_TRANSFER_SELECTOR,
)


class FormulaMockClient:
    """
    Hermetic mock RPC client returning responses based on formula-generated profit curves.
    """

    def __init__(
        self,
        profit_func: Any,
        revert_above_size: Optional[float] = None,
        tax_deducted: int = 0,
    ):
        self.profit_func = profit_func
        self.revert_above_size = revert_above_size
        self.tax_deducted = tax_deducted
        self.call_history: List[Dict[str, Any]] = []
        self.total_calls = 0

    def call_raw(self, method: str, params: list, **kwargs) -> Dict[str, Any]:
        self.total_calls += 1
        self.call_history.append({"method": method, "params": params})

        if method == "eth_call" and params and isinstance(params[0], dict):
            data = str(params[0].get("data", ""))
            sel = data[:10].lower()

            # 1. balanceOf for storage slot discovery
            if sel == "0x70a08231":
                bal_bytes = (1234567890).to_bytes(32, "big")
                return {"ok": True, "result": "0x" + bal_bytes.hex()}

            # 2. probeTransfer for tax testing
            if sel == PROBE_TRANSFER_SELECTOR.lower():
                sent = 1000 * 10**6
                recv = sent - self.tax_deducted
                probe_bytes = sent.to_bytes(32, "big") + recv.to_bytes(32, "big")
                return {"ok": True, "result": "0x" + probe_bytes.hex()}

            # 3. executeArb simulation
            if sel == EXECUTE_ARB_SELECTOR.lower():
                amt_hex = data[-64:]
                amount_in = int(amt_hex, 16)
                size_usdg = amount_in / 1e6

                # Revert if above size threshold
                if self.revert_above_size is not None and size_usdg > self.revert_above_size:
                    msg = "PriceLimitAlreadyExceeded"
                    err_bytes = (
                        bytes.fromhex("08c379a0")
                        + (32).to_bytes(32, "big")
                        + len(msg).to_bytes(32, "big")
                        + msg.encode("utf-8").ljust(32, b"\x00")
                    )
                    raw_tuple = (
                        (32).to_bytes(32, "big")
                        + (0).to_bytes(32, "big")  # sim_success = False
                        + (0).to_bytes(32, "big")
                        + (0).to_bytes(32, "big")
                        + (0).to_bytes(32, "big")
                        + (160).to_bytes(32, "big")
                        + len(err_bytes).to_bytes(32, "big")
                        + err_bytes
                    )
                    return {"ok": True, "result": "0x" + raw_tuple.hex()}

                gross_profit = self.profit_func(size_usdg)
                final_out = int(amount_in + gross_profit * 1e6)
                gross_raw = int(gross_profit * 1e6)

                arb_bytes = (
                    (32).to_bytes(32, "big")
                    + (1).to_bytes(32, "big")  # sim_success = True
                    + (0).to_bytes(32, "big")
                    + final_out.to_bytes(32, "big")
                    + gross_raw.to_bytes(32, "big", signed=True)
                    + (160).to_bytes(32, "big")
                    + (0).to_bytes(32, "big")
                )
                return {"ok": True, "result": "0x" + arb_bytes.hex()}

        return {"ok": True, "result": "0x0"}


def test_deduplication_clusters():
    """
    Tests candidate deduplication into opportunity clusters:
    - Same open_block and shared pool -> same cluster.
    - Same open_block but distinct pools -> different clusters.
    - Representative is candidate with highest realized_net_usdg.
    - Duplicates listed with correct IDs.
    """
    candidates = [
        # Block 100: Candidates A and B share pool_a -> Cluster 1
        {
            "episode_id": "ep-100-a",
            "open_block": 100,
            "pool_a": "0xpool1",
            "pool_b": "0xpool2",
            "verification_status": "VERIFIED",
            "realized_net_usdg": 50.0,
            "optimal_size_usdg": 1000,
            "segment": "STOCK_TOKEN",
        },
        {
            "episode_id": "ep-100-b",
            "open_block": 100,
            "pool_a": "0xpool1",
            "pool_b": "0xpool3",
            "verification_status": "VERIFIED",
            "realized_net_usdg": 80.0,  # Higher profit -> representative
            "optimal_size_usdg": 1500,
            "segment": "STOCK_TOKEN",
        },
        # Block 100: Candidate C has disjoint pools -> Cluster 2
        {
            "episode_id": "ep-100-c",
            "open_block": 100,
            "pool_a": "0xpool4",
            "pool_b": "0xpool5",
            "verification_status": "VERIFIED",
            "realized_net_usdg": 20.0,
            "optimal_size_usdg": 500,
            "segment": "MAINSTREAM",
        },
        # Block 200: Candidate D -> Cluster 3
        {
            "episode_id": "ep-200-d",
            "open_block": 200,
            "pool_a": "0xpool1",
            "pool_b": "0xpool2",
            "verification_status": "VERIFIED",
            "realized_net_usdg": 10.0,
            "optimal_size_usdg": 300,
            "segment": "NICHE_V3_FORK",
        },
        # Unverified candidate -> excluded
        {
            "episode_id": "ep-unverified",
            "open_block": 100,
            "pool_a": "0xpool1",
            "pool_b": "0xpool2",
            "verification_status": "EXEC_REVERT",
            "realized_net_usdg": -0.05,
            "optimal_size_usdg": 100,
            "segment": "STOCK_TOKEN",
        },
    ]

    clusters, meta = deduplicate_candidates(candidates)

    assert meta["total_eligible_candidates"] == 4
    assert meta["total_clusters"] == 3
    assert meta["total_duplicates"] == 1
    assert len(clusters) == 3

    # Check Cluster 1 (Block 100, ep-100-a and ep-100-b)
    cl_1 = next(c for c in clusters if c["open_block"] == 100 and "0xpool1" in c["pools"])
    assert cl_1["representative_episode_id"] == "ep-100-b"
    assert cl_1["radar_net_usdg"] == 80.0
    assert cl_1["duplicate_episode_ids"] == ["ep-100-a"]
    assert cl_1["candidate_count"] == 2

    # Check Cluster 2 (Block 100, ep-100-c)
    cl_2 = next(c for c in clusters if c["open_block"] == 100 and "0xpool4" in c["pools"])
    assert cl_2["representative_episode_id"] == "ep-100-c"
    assert cl_2["duplicate_episode_ids"] == []
    assert cl_2["candidate_count"] == 1

    # Check Cluster 3 (Block 200, ep-200-d)
    cl_3 = next(c for c in clusters if c["open_block"] == 200)
    assert cl_3["representative_episode_id"] == "ep-200-d"
    assert cl_3["candidate_count"] == 1


def test_gradient_and_expansion_internal():
    """
    Tests scale sweep when optimal point is internal (e.g. at multiplier 1.0):
    - Tests base 8 multipliers: {1/8, 1/4, 1/2, 1, 2, 4, 8, 16}.
    - No expansion should be triggered.
    - Exactly 8 scale points in profit_curve.
    """
    # Concave profit curve peaking at size = 1000 (radar size = 1000, m = 1.0)
    def profit_func(s: float) -> float:
        return max(0.0, 50.0 - 0.00005 * (s - 1000.0) ** 2)

    mock_client = FormulaMockClient(profit_func)
    budget_client = CapacityBudgetedRpcClient(mock_client, max_calls=100)

    cluster = {
        "cluster_id": "cl-internal",
        "open_block": 100,
        "block_hash": "0xhash100",
        "pools": ["0xpoola", "0xpoolb"],
        "representative_episode_id": "ep-int",
        "radar_optimal_size_usdg": 1000.0,
        "radar_net_usdg": 50.0,
        "gas_cost_usdg": 0.05,
        "representative": {
            "episode_id": "ep-int",
            "pool_a": "0xpoola",
            "pool_b": "0xpoolb",
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # USDG
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 1000.0,
            "gas_cost_usdg": 0.05,
            "open_block": 100,
            "block_hash": "0xhash100",
            "direction": 1,
        },
    }

    canonical_tokens = {"usdg": {"address": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "decimals": 6}}
    slot_cache: Dict[str, Any] = {}
    price_cache: Dict[str, float] = {}

    res = sweep_cluster_capacity(
        cluster=cluster,
        client=budget_client,
        bytecode="0x608060",
        canonical_tokens=canonical_tokens,
        pool_registry={},
        slot_cache=slot_cache,
        price_cache=price_cache,
        canonical_weth_usdg=None,
    )

    assert res["sweep_status"] == "COMPLETED"
    assert res["expanded_direction"] is None
    assert len(res["profit_curve"]) == 8
    assert res["best_size_usdg"] == 1000.0
    assert abs(res["best_net_usdg"] - (50.0 - 0.05)) < 1e-4


def test_gradient_and_expansion_downwards():
    """
    Tests scale sweep when optimal point is at lower boundary (m = 1/8):
    - Triggers downward expansion by 2 tiers: 1/16 (0.0625) and 1/32 (0.03125).
    - Total points tested: 8 base + 2 expanded = 10 points.
    - expanded_direction == "DOWNWARDS".
    """
    # Profit peaks at very small sizes (e.g. size = 31.25)
    def profit_func(s: float) -> float:
        return max(0.0, 100.0 - s * 0.08)

    mock_client = FormulaMockClient(profit_func)
    budget_client = CapacityBudgetedRpcClient(mock_client, max_calls=100)

    cluster = {
        "cluster_id": "cl-down",
        "open_block": 100,
        "block_hash": "0xhash100",
        "pools": ["0xpoola", "0xpoolb"],
        "representative_episode_id": "ep-down",
        "radar_optimal_size_usdg": 1000.0,
        "radar_net_usdg": 20.0,
        "gas_cost_usdg": 0.05,
        "representative": {
            "episode_id": "ep-down",
            "pool_a": "0xpoola",
            "pool_b": "0xpoolb",
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 1000.0,
            "gas_cost_usdg": 0.05,
            "open_block": 100,
            "block_hash": "0xhash100",
            "direction": 1,
        },
    }

    canonical_tokens = {"usdg": {"address": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "decimals": 6}}
    res = sweep_cluster_capacity(
        cluster=cluster,
        client=budget_client,
        bytecode="0x608060",
        canonical_tokens=canonical_tokens,
        pool_registry={},
        slot_cache={},
        price_cache={},
        canonical_weth_usdg=None,
    )

    assert res["sweep_status"] == "COMPLETED"
    assert res["expanded_direction"] == "DOWNWARDS"
    assert len(res["profit_curve"]) == 10
    mults = [p["multiplier"] for p in res["profit_curve"]]
    assert 0.0625 in mults
    assert 0.03125 in mults
    assert res["best_size_usdg"] == 31.25


def test_gradient_and_expansion_upwards():
    """
    Tests scale sweep when optimal point is at upper boundary (m = 16):
    - Triggers upward expansion by 2 tiers: 32.0 and 64.0.
    - Total points tested: 8 base + 2 expanded = 10 points.
    - expanded_direction == "UPWARDS".
    """
    # Profit increases monotonically with size
    def profit_func(s: float) -> float:
        return s * 0.05

    mock_client = FormulaMockClient(profit_func)
    budget_client = CapacityBudgetedRpcClient(mock_client, max_calls=100)

    cluster = {
        "cluster_id": "cl-up",
        "open_block": 100,
        "block_hash": "0xhash100",
        "pools": ["0xpoola", "0xpoolb"],
        "representative_episode_id": "ep-up",
        "radar_optimal_size_usdg": 100.0,
        "radar_net_usdg": 5.0,
        "gas_cost_usdg": 0.05,
        "representative": {
            "episode_id": "ep-up",
            "pool_a": "0xpoola",
            "pool_b": "0xpoolb",
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100.0,
            "gas_cost_usdg": 0.05,
            "open_block": 100,
            "block_hash": "0xhash100",
            "direction": 1,
        },
    }

    canonical_tokens = {"usdg": {"address": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "decimals": 6}}
    res = sweep_cluster_capacity(
        cluster=cluster,
        client=budget_client,
        bytecode="0x608060",
        canonical_tokens=canonical_tokens,
        pool_registry={},
        slot_cache={},
        price_cache={},
        canonical_weth_usdg=None,
    )

    assert res["sweep_status"] == "COMPLETED"
    assert res["expanded_direction"] == "UPWARDS"
    assert len(res["profit_curve"]) == 10
    mults = [p["multiplier"] for p in res["profit_curve"]]
    assert 32.0 in mults
    assert 64.0 in mults
    assert res["best_size_usdg"] == 6400.0


def test_budget_exhaustion(tmp_path: Path):
    """
    Tests hard RPC budget enforcement:
    - Setting max_calls low (e.g. 5) halts sweep cleanly.
    - Marks budget_exhausted=True and sweep_status="BUDGET_EXHAUSTED".
    - Untested clusters are listed in untested_clusters.
    """
    mock_client = FormulaMockClient(lambda s: 10.0)

    # 3 clusters in different blocks
    candidates = [
        {
            "episode_id": f"ep-{b}",
            "open_block": b,
            "pool_a": f"0xpool_{b}_a",
            "pool_b": f"0xpool_{b}_b",
            "tokens": [
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "optimal_size_usdg": 100,
            "verification_status": "VERIFIED",
            "realized_net_usdg": 10.0,
            "gas_cost_usdg": 0.05,
            "segment": "STOCK_TOKEN",
        }
        for b in [100, 200, 300]
    ]

    verify_file = tmp_path / "verify.json"
    verify_file.write_text(json.dumps({"candidates": candidates}), encoding="utf-8")

    fcfs_file = tmp_path / "fcfs.json"
    fcfs_file.write_text(json.dumps({"parameters": {}, "per_scenario": {}}), encoding="utf-8")

    out_file = tmp_path / "out.json"
    max_budget = 5

    res = run_capacity_sweep(
        verify_path=verify_file,
        fcfs_path=fcfs_file,
        out_path=out_file,
        max_calls=max_budget,
        client=mock_client,
        bytecode="0x608060",
    )

    summary = res["summary"]
    assert summary["budget_exhausted"] is True
    assert summary["rpc_calls"]["total_calls"] == max_budget
    assert len(summary["untested_clusters"]) > 0


def test_max_profitable_interval():
    """
    Tests bracketed interval calculation for max profitable size:
    - Disallows fake interpolation.
    - Tests zero crossing: [max_pos, next_size].
    - Tests all profitable: [max_size, None].
    - Tests none profitable: [None, min_size].
    """
    # Case 1: Intermediate zero crossing (profitable at 500, unprofitable at 1000)
    curve_1 = [
        {"size_usdg": 125.0, "realized_net_usdg": 10.0},
        {"size_usdg": 250.0, "realized_net_usdg": 20.0},
        {"size_usdg": 500.0, "realized_net_usdg": 15.0},
        {"size_usdg": 1000.0, "realized_net_usdg": -2.0},
        {"size_usdg": 2000.0, "realized_net_usdg": -10.0},
    ]
    max_size_1, interval_1, str_1 = compute_max_profitable_interval(curve_1)
    assert max_size_1 == 500.0
    assert interval_1 == [500.0, 1000.0]
    assert "[500.0000, 1000.0000] USDG" in str_1

    # Case 2: All points profitable (even largest tested)
    curve_2 = [
        {"size_usdg": 100.0, "realized_net_usdg": 5.0},
        {"size_usdg": 200.0, "realized_net_usdg": 10.0},
        {"size_usdg": 400.0, "realized_net_usdg": 15.0},
    ]
    max_size_2, interval_2, str_2 = compute_max_profitable_interval(curve_2)
    assert max_size_2 == 400.0
    assert interval_2 == [400.0, None]
    assert ">=400.0000 USDG" in str_2

    # Case 3: None profitable
    curve_3 = [
        {"size_usdg": 100.0, "realized_net_usdg": -1.0},
        {"size_usdg": 200.0, "realized_net_usdg": -5.0},
    ]
    max_size_3, interval_3, str_3 = compute_max_profitable_interval(curve_3)
    assert max_size_3 is None
    assert interval_3 == [None, 100.0]
    assert "< 100.0000 USDG" in str_3


def test_fcfs_docking_and_unmatched(tmp_path: Path):
    """
    Tests docking with FCFS race model:
    - Matches WIN, TIE_UNCERTAIN, LOSE correctly.
    - Unmatched episodes labeled strictly as UNMATCHED.
    - Aggregates Σbest_net for each category.
    """
    clusters = [
        {"cluster_id": "cl-1", "representative_episode_id": "ep-win", "best_net_usdg": 100.0},
        {"cluster_id": "cl-2", "representative_episode_id": "ep-tie", "best_net_usdg": 50.0},
        {"cluster_id": "cl-3", "representative_episode_id": "ep-lose", "best_net_usdg": 25.0},
        {"cluster_id": "cl-4", "representative_episode_id": "ep-ghost", "best_net_usdg": 10.0},
    ]

    fcfs_payload = {
        "parameters": {
            "scenarios": {
                "chengdu_feed_p1": {"infrastructure": "Feed"},
            }
        },
        "per_scenario": {
            "chengdu_feed_p1": {
                "win_episodes": ["ep-win"],
                "tie_episodes": ["ep-tie"],
                "lose_episodes": ["ep-lose"],
            }
        },
        "sample_summary": {
            "valid_trading_days": ["2026-09-23"],
            "valid_trading_days_count": 1,
        },
    }

    fcfs_file = tmp_path / "fcfs_mock.json"
    fcfs_file.write_text(json.dumps(fcfs_payload), encoding="utf-8")

    derating = dock_fcfs_race_model(fcfs_path=fcfs_file, clusters=clusters)
    sc = derating["scenarios"]["chengdu_feed_p1"]

    assert sc["WIN"]["count"] == 1
    assert sc["WIN"]["sum_best_net_usdg"] == 100.0
    assert sc["TIE_UNCERTAIN"]["count"] == 1
    assert sc["TIE_UNCERTAIN"]["sum_best_net_usdg"] == 50.0
    assert sc["LOSE"]["count"] == 1
    assert sc["LOSE"]["sum_best_net_usdg"] == 25.0
    assert sc["UNMATCHED"]["count"] == 1
    assert sc["UNMATCHED"]["sum_best_net_usdg"] == 10.0
    assert sc["match_rate"] == 0.75


def test_daily_extrapolation_degenerate(tmp_path: Path):
    """
    Tests that when valid trading days n=1 < 3, extrapolation is strictly DEGENERATE
    and no numeric daily/annual extrapolation values are output.
    """
    clusters = [
        {"cluster_id": "cl-1", "representative_episode_id": "ep-1", "best_net_usdg": 100.0},
    ]
    fcfs_payload = {
        "sample_summary": {
            "valid_trading_days": ["2026-09-23"],
            "valid_trading_days_count": 1,
        }
    }
    fcfs_file = tmp_path / "fcfs.json"
    fcfs_file.write_text(json.dumps(fcfs_payload), encoding="utf-8")

    derating = dock_fcfs_race_model(fcfs_path=fcfs_file, clusters=clusters)
    extrap = derating["extrapolation_status"]

    assert extrap["is_degenerate"] is True
    assert extrap["daily_extrapolation"] == "DEGENERATE"
    assert extrap["annual_extrapolation"] == "DEGENERATE"
    assert "DEGENERATE" in extrap["extrapolation_reason"]
    # Ensure no fabricated floats in extrapolation dict
    assert "daily_net_profit_usdg" not in extrap
    assert "annual_net_profit_usdg" not in extrap


def test_verdict_flipping_anti_fabrication():
    """
    Tests that verdict flips strictly with numeric criteria:
    - sum_best_net > 0 -> POSITIVE_CAPACITY_CONFIRMED
    - sum_best_net <= 0 -> NEGATIVE
    - offline_only -> INSUFFICIENT_EVIDENCE
    """
    # 1. Positive
    v_pos, r_pos = determine_capacity_verdict(
        cluster_count=5,
        swept_count=5,
        sum_best_net=150.0,
        offline_only=False,
        budget_exhausted=False,
        valid_segments=["STOCK_TOKEN", "MAINSTREAM"],
        degenerate_segments=[],
    )
    assert v_pos == "POSITIVE_CAPACITY_CONFIRMED"

    # 2. Negative
    v_neg, r_neg = determine_capacity_verdict(
        cluster_count=5,
        swept_count=5,
        sum_best_net=-2.5,
        offline_only=False,
        budget_exhausted=False,
        valid_segments=["STOCK_TOKEN", "MAINSTREAM"],
        degenerate_segments=[],
    )
    assert v_neg == "NEGATIVE"

    # 3. Offline
    v_off, r_off = determine_capacity_verdict(
        cluster_count=5,
        swept_count=5,
        sum_best_net=150.0,
        offline_only=True,
        budget_exhausted=False,
        valid_segments=["STOCK_TOKEN", "MAINSTREAM"],
        degenerate_segments=[],
    )
    assert v_off == "INSUFFICIENT_EVIDENCE"
    assert r_off == "OFFLINE_NO_RPC"


def test_cli_offline_real_data(tmp_path: Path):
    """
    Hermetic test for offline capacity sweep using sealed fixture:
    tools/fixtures/capsweep/exec_verify_sample.json.
    - Zero RPC calls issued.
    - Verifies 16 candidate fixture: 15 verified positive candidates and 1 UNSUPPORTED_EXEC_VENUE_V4.
    - Verifies formation of 4 opportunity clusters and 11 duplicates:
      * 12 candidates in block 70934846 collapse into 1 cluster (1 rep, 11 duplicates)
      * 1 candidate in block 70809143 forms 1 single-candidate cluster (0 duplicates)
      * 2 candidates in block 70847089 form 2 independent clusters in the same block (0 duplicates each)
    - Verifies PROVENANCE.md exists with correct SHA-256 and candidate episode IDs.
    - Fails if fixture is missing (does NOT skip).
    """
    fixture_dir = ROOT / "tools" / "fixtures" / "capsweep"
    fixture_verify = fixture_dir / "exec_verify_sample.json"
    fixture_prov = fixture_dir / "PROVENANCE.md"

    # Must fail, NOT skip, if fixture is missing
    assert fixture_verify.is_file(), f"Hermetic fixture missing: {fixture_verify}"
    assert fixture_prov.is_file(), f"Provenance documentation missing: {fixture_prov}"

    # Verify provenance contents
    prov_text = fixture_prov.read_text(encoding="utf-8")
    assert "2c813db51d1d5a598dddc055244570bb805122b914e9dad5ffbafd1a2e4a38f7" in prov_text
    assert "ep-cp-70934846-171348" in prov_text
    assert "ep-cp-70809143-155777" in prov_text
    assert "ep-cp-70847089-160549" in prov_text
    assert "ep-cp-70847089-160556" in prov_text
    assert "ep-cp-70886471-167004" in prov_text

    # Use existing or hermetic dummy FCFS file
    real_fcfs = ROOT / "reports" / "audit8" / "FCFS_RACE_MODEL.json"
    if not real_fcfs.is_file():
        real_fcfs = tmp_path / "dummy_fcfs.json"
        real_fcfs.write_text(json.dumps({"parameters": {}, "per_scenario": {}}), encoding="utf-8")

    out_file = tmp_path / "offline_fixture.json"

    res = run_capacity_sweep(
        verify_path=fixture_verify,
        fcfs_path=real_fcfs,
        out_path=out_file,
        offline_only=True,
    )

    summary = res["summary"]
    assert summary["evidence_level"] == EVIDENCE_LEVEL
    assert summary["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert summary["total_verified_candidates"] == 15
    assert summary["cluster_count"] == 4
    assert summary["duplicates_count"] == 11
    assert summary["swept_cluster_count"] == 4
    assert summary["rpc_calls"]["total_calls"] == 0

    assert round(summary["sum_best_net_usdg"], 6) == 236.458638
    assert summary["sum_best_size_usdg"] == 4400.0
    assert summary["max_single_block_concurrent_size_usdg"] == 3300.0

    # Verify cluster composition
    clusters_by_id = {c["cluster_id"]: c for c in res["clusters"]}
    cl_70934846 = clusters_by_id["cluster-70934846-0"]
    assert cl_70934846["candidate_count"] == 12
    assert cl_70934846["duplicate_count"] == 11
    assert cl_70934846["representative_episode_id"] == "ep-cp-70934846-171348"

    cl_70809143 = clusters_by_id["cluster-70809143-0"]
    assert cl_70809143["candidate_count"] == 1
    assert cl_70809143["duplicate_count"] == 0
    assert cl_70809143["representative_episode_id"] == "ep-cp-70809143-155777"

    cl_70847089_0 = clusters_by_id["cluster-70847089-0"]
    assert cl_70847089_0["candidate_count"] == 1
    assert cl_70847089_0["duplicate_count"] == 0
    assert cl_70847089_0["representative_episode_id"] == "ep-cp-70847089-160549"

    cl_70847089_1 = clusters_by_id["cluster-70847089-1"]
    assert cl_70847089_1["candidate_count"] == 1
    assert cl_70847089_1["duplicate_count"] == 0
    assert cl_70847089_1["representative_episode_id"] == "ep-cp-70847089-160556"

    # Verify race_by_scenario exists in summary
    assert "race_by_scenario" in summary
    assert "chengdu_feed_p1" in summary["race_by_scenario"]


def test_race_by_scenario_synthetic_fixture():
    """
    synthetic_test_fixture:
    Verifies direct FCFS race model classification and discretization on synthetic fixture:
    - Verifies k -> ((k-1)Δ, (k+1)Δ) discretization rules:
      * Same-block close (k = 0): (0, Δ) -> TIE_UNCERTAIN when L < Δ, LOSE when L >= Δ, never WIN.
      * k = 1: (0, 2Δ) -> TIE_UNCERTAIN when L < 2Δ, LOSE when L >= 2Δ.
      * k = 3: (2Δ, 4Δ) -> WIN when L < 2Δ, TIE_UNCERTAIN when 2Δ <= L < 4Δ, LOSE when L >= 4Δ.
      * k = 15: (14Δ, 16Δ) -> WIN when L < 14Δ.
    - close_block missing (None) -> CENSORED (strictly counted separately, never WIN).
    - Collection gap intersection -> CENSORED.
    - Missing open_block / unresolvable episode -> MISSING_FIELDS.
    """
    # synthetic_test_fixture: Δ = 0.10s
    delta = 0.10
    latency_data = {
        "empirical_block_interval_sec": delta,
        "scenarios": {
            "ultra_fast": {"infrastructure": "AWS us-east-2", "median_ms": 15.0, "status": "ASSUMED"},   # L = 0.015s
            "mid_feed": {"infrastructure": "Chengdu Feed", "median_ms": 250.0},                          # L = 0.250s
            "slow_rpc": {"infrastructure": "Public RPC", "median_ms": 1000.0},                           # L = 1.000s
        },
    }

    # Synthetic clusters with representatives
    clusters = [
        # 1. k = 0 (same block): open 1000, close 1000 -> interval (0, Δ) = (0, 0.10s)
        {
            "cluster_id": "cl-k0",
            "representative_episode_id": "ep-k0",
            "best_net_usdg": 10.0,
            "best_size_usdg": 100.0,
            "representative": {"episode_id": "ep-k0", "open_block": 1000, "close_block": 1000},
        },
        # 2. k = 1: open 1000, close 1001 -> interval (0, 2Δ) = (0, 0.20s)
        {
            "cluster_id": "cl-k1",
            "representative_episode_id": "ep-k1",
            "best_net_usdg": 20.0,
            "best_size_usdg": 200.0,
            "representative": {"episode_id": "ep-k1", "open_block": 1000, "close_block": 1001},
        },
        # 3. k = 3: open 1000, close 1003 -> interval (2Δ, 4Δ) = (0.20s, 0.40s)
        {
            "cluster_id": "cl-k3",
            "representative_episode_id": "ep-k3",
            "best_net_usdg": 30.0,
            "best_size_usdg": 300.0,
            "representative": {"episode_id": "ep-k3", "open_block": 1000, "close_block": 1003},
        },
        # 4. k = 15: open 1000, close 1015 -> interval (14Δ, 16Δ) = (1.40s, 1.60s)
        {
            "cluster_id": "cl-k15",
            "representative_episode_id": "ep-k15",
            "best_net_usdg": 40.0,
            "best_size_usdg": 400.0,
            "representative": {"episode_id": "ep-k15", "open_block": 1000, "close_block": 1015},
        },
        # 5. close_block missing (None) -> CENSORED
        {
            "cluster_id": "cl-unclosed",
            "representative_episode_id": "ep-unclosed",
            "best_net_usdg": 50.0,
            "best_size_usdg": 500.0,
            "representative": {"episode_id": "ep-unclosed", "open_block": 1000, "close_block": None},
        },
        # 6. Intersects collection gap [2005, 2015] -> CENSORED
        {
            "cluster_id": "cl-gap",
            "representative_episode_id": "ep-gap",
            "best_net_usdg": 60.0,
            "best_size_usdg": 600.0,
            "representative": {"episode_id": "ep-gap", "open_block": 2000, "close_block": 2010},
        },
        # 7. Missing open_block -> MISSING_FIELDS
        {
            "cluster_id": "cl-missing",
            "representative_episode_id": "ep-missing",
            "best_net_usdg": 70.0,
            "best_size_usdg": 700.0,
            "representative": {"episode_id": "ep-missing", "open_block": None, "close_block": 1005},
        },
    ]

    integrity_data = {
        "gaps": [{"start_block": 2005, "end_block": 2015}],
        "latest_durable_block": 5000,
    }

    res = evaluate_race_by_scenario(
        clusters=clusters,
        radar_data={},
        latency_data=latency_data,
        integrity_data=integrity_data,
    )

    # 1. ultra_fast (L = 0.015s):
    # - ep-k0: L < Δ -> TIE_UNCERTAIN
    # - ep-k1: L < 2Δ -> TIE_UNCERTAIN
    # - ep-k3: L < 2Δ (lower bound) -> WIN
    # - ep-k15: L < 14Δ (lower bound) -> WIN
    # - ep-unclosed: close_block is None -> CENSORED (never WIN)
    # - ep-gap: hits gap -> CENSORED
    # - ep-missing: open_block None -> MISSING_FIELDS
    uf = res["ultra_fast"]
    assert uf["WIN"]["n"] == 2
    assert uf["WIN"]["sum_best_net_usdg"] == 70.0
    assert uf["WIN"]["sum_best_size_usdg"] == 700.0
    assert set(uf["WIN"]["cluster_ids"]) == {"cl-k3", "cl-k15"}

    assert uf["TIE"]["n"] == 2
    assert uf["TIE"]["sum_best_net_usdg"] == 30.0
    assert set(uf["TIE"]["cluster_ids"]) == {"cl-k0", "cl-k1"}

    assert uf["LOSE"]["n"] == 0

    assert uf["CENSORED"]["n"] == 2
    assert uf["CENSORED"]["sum_best_net_usdg"] == 110.0
    assert set(uf["CENSORED"]["cluster_ids"]) == {"cl-unclosed", "cl-gap"}

    assert uf["MISSING_FIELDS"]["n"] == 1
    assert uf["MISSING_FIELDS"]["cluster_ids"] == ["cl-missing"]

    # 2. mid_feed (L = 0.250s):
    # - ep-k0: L >= Δ -> LOSE
    # - ep-k1: L >= 2Δ (0.20s) -> LOSE
    # - ep-k3: 0.20s <= L < 0.40s -> TIE_UNCERTAIN
    # - ep-k15: L < 1.40s -> WIN
    # - CENSORED: 2
    # - MISSING: 1
    mf = res["mid_feed"]
    assert mf["WIN"]["n"] == 1
    assert mf["WIN"]["sum_best_net_usdg"] == 40.0
    assert mf["WIN"]["cluster_ids"] == ["cl-k15"]

    assert mf["TIE"]["n"] == 1
    assert mf["TIE"]["sum_best_net_usdg"] == 30.0
    assert mf["TIE"]["cluster_ids"] == ["cl-k3"]

    assert mf["LOSE"]["n"] == 2
    assert mf["LOSE"]["sum_best_net_usdg"] == 30.0
    assert set(mf["LOSE"]["cluster_ids"]) == {"cl-k0", "cl-k1"}

    assert mf["CENSORED"]["n"] == 2
    assert mf["MISSING_FIELDS"]["n"] == 1

    # 3. slow_rpc (L = 1.000s):
    # - ep-k0: LOSE
    # - ep-k1: LOSE
    # - ep-k3: L >= 0.40s -> LOSE
    # - ep-k15: L < 1.40s -> WIN
    # - CENSORED: 2
    # - MISSING: 1
    sr = res["slow_rpc"]
    assert sr["WIN"]["n"] == 1
    assert sr["WIN"]["sum_best_net_usdg"] == 40.0
    assert sr["WIN"]["cluster_ids"] == ["cl-k15"]

    assert sr["TIE"]["n"] == 0

    assert sr["LOSE"]["n"] == 3
    assert sr["LOSE"]["sum_best_net_usdg"] == 60.0
    assert set(sr["LOSE"]["cluster_ids"]) == {"cl-k0", "cl-k1", "cl-k3"}

    assert sr["CENSORED"]["n"] == 2
    assert sr["MISSING_FIELDS"]["n"] == 1


def test_no_forbidden_prompt_phrases_in_source():
    """
    Asserts that prompt instruction phrases like '不要粉饰' are not copied into the tool source.
    """
    src_file = ROOT / "tools" / "exec_capacity_sweep.py"
    text = src_file.read_text(encoding="utf-8")
    assert "不要粉饰" not in text


