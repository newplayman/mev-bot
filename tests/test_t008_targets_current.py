"""
tests/test_t008_targets_current.py

Unit and integration tests for T008 Targets Current Generator and Verifier.
Follows all strict verification principles:
1. Dynamic verdict assertions (verdicts follow criteria variables).
2. Exact numerical assertions with differences calculated.
3. Degeneracy assertions (n < 5 deemed DEGENERATE).
4. Mutation testing for verdict and degeneracy flipping.
"""

import os
import json
import pytest
from decimal import Decimal
from tools.t008_targets_current import (
    load_raw_sources,
    extract_five_candidates,
    build_isolated_inputs_and_write,
    create_source_provenance,
    create_measurement_plan,
    generate_targets_manifest,
    evaluate_sample_degeneracy,
    evaluate_q1_q2_mutex,
    assemble_verdict_static_readiness,
    sha256_file,
    DEST_BASE_DIR
)


@pytest.fixture(scope="module")
def sources():
    return load_raw_sources()


@pytest.fixture(scope="module")
def candidates(sources):
    return extract_five_candidates(sources)


def test_candidates_order_and_identity(candidates):
    """Test candidate ordering strictly follows verification preparation order."""
    expected_order = [
        ("T018_ROUTE_1", "PRIMARY_CALIBRATION", 1),
        ("T018_ROUTE_2", "PARALLEL_CALIBRATION", 2),
        ("T018_ROUTE_3", "PARALLEL_CALIBRATION", 3),
        ("T018_ROUTE_4", "PARALLEL_CALIBRATION", 4),
        ("T008_PROPOSAL_3", "NEW_RANGE_EXPLORATION", 5)
    ]
    assert len(candidates) == 5, f"Expected 5 candidates, got {len(candidates)}"
    for idx, (expected_id, expected_role, expected_seq) in enumerate(expected_order):
        c = candidates[idx]
        assert c["route_id"] == expected_id, f"Index {idx} route_id mismatch: {c['route_id']} vs {expected_id}"
        assert c["route_role"] == expected_role, f"Index {idx} route_role mismatch: {c['route_role']} vs {expected_role}"
        assert c["preparation_order"] == expected_seq, f"Index {idx} order mismatch: {c['preparation_order']} vs {expected_seq}"


def test_candidates_two_pools_and_venues(candidates):
    """Test every candidate has exact two pools, valid addresses, and supported venues."""
    for c in candidates:
        assert c["pool_cheap"]["address"] is not None
        assert c["pool_expensive"]["address"] is not None
        assert c["pool_cheap"]["address"] != c["pool_expensive"]["address"]
        assert c["pool_cheap"]["venue"] in ["uniswap_v4", "uniswap_v3"]
        assert c["pool_expensive"]["venue"] in ["uniswap_v4", "uniswap_v3"]
        assert c["input_readiness"] == "STATIC_INPUT_READY"
        assert c["runtime_status"] == "NOT_RUN"
        assert len(c["blockers"]) == 0


def test_tax_evaluation_and_order_tax_status(candidates):
    """Test tax keys and order tax status KNOWN with zero deficit."""
    for c in candidates:
        tax_eval = c["tax_evaluation"]
        assert tax_eval["order_tax_status"] == "KNOWN"
        assert tax_eval["deficit_bps_cheap"] == 0.0
        assert tax_eval["deficit_bps_expensive"] == 0.0
        assert tax_eval["raw_status_cheap"] == "OK"
        assert tax_eval["raw_status_expensive"] == "OK"
        assert tax_eval["key_cheap"] is not None
        assert tax_eval["key_expensive"] is not None

    # T008_PROPOSAL_3 specifically shares the same V4_POOLMANAGER tax key across both legs
    p3 = [c for c in candidates if c["route_id"] == "T008_PROPOSAL_3"][0]
    assert p3["tax_evaluation"]["key_cheap"] == p3["tax_evaluation"]["key_expensive"]
    assert "V4_POOLMANAGER" in p3["tax_evaluation"]["key_cheap"]


def test_historical_t018_event_attribution_and_degeneracy(candidates):
    """Test event attribution for T018 routes and exact degeneracy threshold."""
    expected_attribution = {
        "T018_ROUTE_1": {"seqs": [4, 5, 6], "n": 3, "degen": True},
        "T018_ROUTE_2": {"seqs": [7], "n": 1, "degen": True},
        "T018_ROUTE_3": {"seqs": [13, 14], "n": 2, "degen": True},
        "T018_ROUTE_4": {"seqs": [16], "n": 1, "degen": True},
        "T008_PROPOSAL_3": {"seqs": [], "n": 0, "degen": True}
    }
    for c in candidates:
        rid = c["route_id"]
        exp = expected_attribution[rid]
        calib = c["historical_calibration"]
        actual_seqs = [x["candidate_seq"] for x in calib["candidates_details"]]
        assert actual_seqs == exp["seqs"], f"{rid} seqs mismatch: {actual_seqs} vs {exp['seqs']}"
        assert calib["sample_count_n"] == exp["n"], f"{rid} n mismatch: {calib['sample_count_n']} vs {exp['n']}"
        assert calib["is_degenerate"] is True
        assert calib["degeneracy_status"] == "DEGENERATE"


def test_q1_q2_mutex_and_inflation_calculation():
    """Test q1/q2 mutual exclusivity and numerical difference calculation."""
    q1_sum = "3.218674866342758997012800428"
    q2_sum = "3.160995866342758997012800428"
    eval_res = evaluate_q1_q2_mutex(q1_sum, q2_sum)

    expected_double_counted = Decimal(q1_sum) + Decimal(q2_sum)
    expected_inflation = Decimal(q2_sum)

    assert Decimal(eval_res["erroneous_double_counted_gross_usd"]) == expected_double_counted
    assert Decimal(eval_res["inflation_difference_usd"]) == expected_inflation
    assert eval_res["mutual_exclusive"] is True
    assert "MUTUALLY_EXCLUSIVE_CONFIRMED" in eval_res["dynamic_verdict"]


def test_verdict_and_degeneracy_mutation():
    """Mutation test: test criteria flipping when parameters vary."""
    # 1. Degeneracy flipping
    is_deg_3, status_3, _ = evaluate_sample_degeneracy(3, threshold=5)
    assert is_deg_3 is True
    assert status_3 == "DEGENERATE"

    is_deg_5, status_5, _ = evaluate_sample_degeneracy(5, threshold=5)
    assert is_deg_5 is False
    assert status_5 == "STATISTICALLY_SUFFICIENT"

    is_deg_10, status_10, _ = evaluate_sample_degeneracy(10, threshold=5)
    assert is_deg_10 is False
    assert status_10 == "STATISTICALLY_SUFFICIENT"

    # 2. Static readiness verdict flipping
    ready_verdict = assemble_verdict_static_readiness("ROUTE_X", 0, "KNOWN", 0.0, 0.0)
    assert ready_verdict.startswith("VERDICT_STATIC_READY")
    assert "input_status=STATIC_INPUT_READY" in ready_verdict

    blocked_verdict_1 = assemble_verdict_static_readiness("ROUTE_X", 1, "KNOWN", 0.0, 0.0)
    assert blocked_verdict_1.startswith("VERDICT_STATIC_BLOCKED")

    blocked_verdict_2 = assemble_verdict_static_readiness("ROUTE_X", 0, "UNKNOWN", 0.0, 0.0)
    assert blocked_verdict_2.startswith("VERDICT_STATIC_BLOCKED")


def test_generated_files_integrity_and_stub_safety():
    """Test all generated files exist in DEST_BASE_DIR and pair_persistence is safe stub."""
    assert os.path.isdir(DEST_BASE_DIR)
    
    # Core manifests
    manifest_path = os.path.join(DEST_BASE_DIR, "targets_manifest.json")
    m_plan_path = os.path.join(DEST_BASE_DIR, "measurement_plan.json")
    src_prov_path = os.path.join(DEST_BASE_DIR, "sourceprovenance.json")
    report_path = os.path.join(DEST_BASE_DIR, "REPORT.md")
    delivery_path = os.path.join(DEST_BASE_DIR, "delivery.json")

    for p in [manifest_path, m_plan_path, src_prov_path, report_path, delivery_path]:
        assert os.path.isfile(p), f"Missing core file: {p}"
        assert os.path.getsize(p) > 0

    # 5 isolated input groups
    group_slugs = [
        "inputs_t018_route_1",
        "inputs_t018_route_2",
        "inputs_t018_route_3",
        "inputs_t018_route_4",
        "inputs_t008_proposal_3"
    ]
    core_fnames = [
        "watchlist.json",
        "pool_whitelist.json",
        "tax_cache.json",
        "plan_config.json",
        "pair_persistence.json",
        "route_filter.json"
    ]

    for gslug in group_slugs:
        gdir = os.path.join(DEST_BASE_DIR, gslug)
        assert os.path.isdir(gdir), f"Missing group directory: {gdir}"
        for cf in core_fnames:
            cfp = os.path.join(gdir, cf)
            assert os.path.isfile(cfp), f"Missing file {cf} in {gslug}"
            assert os.path.getsize(cfp) > 0

        # Detailed checks on watchlist & whitelist
        with open(os.path.join(gdir, "watchlist.json")) as f:
            wl = json.load(f)
        with open(os.path.join(gdir, "pool_whitelist.json")) as f:
            pw = json.load(f)
        assert len(wl["pools"]) == 2, f"{gslug} watchlist pools count != 2"
        assert len(wl["pair_index"]) == 1, f"{gslug} watchlist pair_index count != 1"
        assert len(pw) == 2, f"{gslug} pool_whitelist count != 2"

        # Check pair_persistence stub safety
        with open(os.path.join(gdir, "pair_persistence.json")) as f:
            pp = json.load(f)
        assert pp["status"] == "REFERENCE_STUB_CANNOT_RUN_DIRECTLY"
        assert pp["reference_sha256"] == "ccd34de3613dfda7ac3473803998f1bd84830eb0b2ce648ed4b1fbfcb05b7e61"


def test_measurement_plan_specifications():
    """Test measurement plan parameters, duration, single engine, and delayed feed epoch."""
    m_plan_path = os.path.join(DEST_BASE_DIR, "measurement_plan.json")
    with open(m_plan_path, "r") as f:
        m_plan = json.load(f)

    assert m_plan["target_count"] == 5
    assert len(m_plan["groups"]) == 5

    for g in m_plan["groups"]:
        assert g["min_valid_duration_seconds"] >= 3600
        assert g["execution_mode"] == "SEQUENTIAL_INDEPENDENT"
        assert g["engine_instance"] == "ISOLATED_SINGLE_ENGINE_PER_GROUP"
        assert g["net_revenue_and_capture_fee_policy"]["status"] == "UNKNOWN"
        assert g["net_revenue_and_capture_fee_policy"]["net_revenue_usd"] is None
        assert g["net_revenue_and_capture_fee_policy"]["capture_fee_usd"] is None

    delayed_feed = m_plan["delayed_feed_era"]
    assert delayed_feed["era_policy"] == "DELAYED_FEED_ONLY"
    assert delayed_feed["incident_timestamp_utc"] == "2026-10-09T00:16:00Z"
    assert delayed_feed["reported_lag_ms"] == 500
    assert delayed_feed["lag_status"] == "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
    assert delayed_feed["recovery_status"] == "UNKNOWN"
    assert delayed_feed["certification_verdict"] == "REAL_CAP_NET_MISSING_NO_GO_ROUND_3"
