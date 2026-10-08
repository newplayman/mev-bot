"""
test_t008_route_recurrence.py

Comprehensive test suite for T008 Offline Route Recurrence Census.
Validates:
- Exact SHA256 hashes of inputs
- Block gap detection and valid observation window calculation
- Basis transaction loading and integrity checks (duplicate conflicts, unknown nets, non-finite values)
- Route grouping with exact ordered pools, tokens, and UNKNOWN direction
- Absence of double counting compared to naive per-pool summation
- Bin-level degeneration checks (n < 5) and leave-top-bin retention metrics
- Diagnostic cohorts extraction (observed_from <= 1/2/5, tx >= 5)
- Historical audit of T018 7 seed routes
- Dynamic verdict assembly without hardcoded static conclusions
- Output manifest delivery with author='worker'
"""

import os
import json
import pytest
from decimal import Decimal

from tools.chain_census.t008_route_recurrence import (
    compute_sha256,
    load_basis_data,
    parse_metadata_segments,
    analyze_route_recurrence,
    evaluate_diagnostic_cohorts,
    audit_seed_routes,
    compile_counterexamples_and_audits,
    generate_worker_delivery,
    run_pipeline,
    DEFAULT_BASIS_PATH,
    DEFAULT_OLD_SEVEN_ROUTES_PATH,
    DEFAULT_SEED_ASSOCIATIONS_PATH,
    DEFAULT_OUT_DIR
)

EXPECTED_BASIS_SHA = "2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1"
EXPECTED_OLD_SEVEN_SHA = "67938070b6242d230836a356ca892f9d815128a270eccd7c1188e8942e030206"
EXPECTED_SEED_ASSOC_SHA = "29299634de2a06299a9c7461bbcde73a070a2c77166266f01ac82c82022c4d4c"


def test_input_file_hashes():
    """Verify exact SHA256 of supplied read-only evidence files."""
    assert compute_sha256(DEFAULT_BASIS_PATH) == EXPECTED_BASIS_SHA
    assert compute_sha256(DEFAULT_OLD_SEVEN_ROUTES_PATH) == EXPECTED_OLD_SEVEN_SHA
    assert compute_sha256(DEFAULT_SEED_ASSOCIATIONS_PATH) == EXPECTED_SEED_ASSOC_SHA


def test_metadata_segments_and_gaps():
    """Verify segment parsing, window seconds, and block gap detection."""
    meta, _, _ = load_basis_data(DEFAULT_BASIS_PATH)
    segments_meta, total_hours, gaps = parse_metadata_segments(meta)

    assert len(segments_meta) == 5
    # Total window seconds should match 71999.4132479 s -> 19.9998370133h
    assert str(total_hours).startswith("19.999837")

    # Verify 4 gaps between 5 segments
    assert len(gaps) == 4
    total_gap_blocks = sum(g["gap_blocks"] for g in gaps)
    assert total_gap_blocks == (1268 + 1190 + 1179 + 1140)
    for g in gaps:
        assert g["gap_blocks"] > 0
        assert "Cannot assume zero tx" in g["note"]


def test_basis_data_integrity():
    """Verify transaction count, zero duplicate conflicts, finite values, and unknown nets."""
    _, txs, integrity = load_basis_data(DEFAULT_BASIS_PATH)

    assert integrity["total_lines_read"] == 12403
    assert integrity["unique_tx_hashes"] == 12403
    assert integrity["duplicate_tx_conflicts"] == 0
    assert integrity["duplicate_conflict_details"] == []
    assert integrity["non_finite_count"] == 0
    assert integrity["null_net_count"] == 149

    status_dist = integrity["status_distribution"]
    assert status_dist.get("CONFIRMED") == 6610
    assert status_dist.get("CONFIRMED_SINK") == 5793
    assert status_dist.get("CONFIRMED") + status_dist.get("CONFIRMED_SINK") == 12403


def test_route_aggregation_and_direction():
    """Verify grouping by exact ordered pools, tokens, and UNKNOWN direction."""
    meta, txs, _ = load_basis_data(DEFAULT_BASIS_PATH)
    segments_meta, total_hours, _ = parse_metadata_segments(meta)
    overall_stats, routes = analyze_route_recurrence(txs, segments_meta, total_hours)

    assert overall_stats["total_basis_txs"] == 12403
    assert overall_stats["distinct_routes_count"] == 5463

    for r_key, r in routes.items():
        pools, tokens, direction = r_key
        assert direction == "UNKNOWN"
        assert r["direction"] == "UNKNOWN"
        assert r["tx_count"] >= 1
        assert r["distinct_observed_from"] == len(r["observed_from_sample"]) if r["distinct_observed_from"] <= 10 else True
        assert r["distinct_observed_from"] >= 1
        assert "Observed from address is only a transactional invoker" in r["observed_from_note"]


def test_no_double_counting_and_reconciliation():
    """Verify unique tx route allocation eliminates naive pool-level multi-hop double counting."""
    meta, txs, integrity = load_basis_data(DEFAULT_BASIS_PATH)
    segments_meta, total_hours, gaps = parse_metadata_segments(meta)
    overall_stats, routes = analyze_route_recurrence(txs, segments_meta, total_hours)
    counterexamples = compile_counterexamples_and_audits(txs, segments_meta, gaps, integrity, routes)

    dc_info = counterexamples["pool_order_and_double_count_elimination"]
    assert dc_info["double_count_inflation_usd"] > Decimal("0")
    # Naive pool net is higher than unique tx net
    assert dc_info["naive_per_pool_inflated_net_usd"] > dc_info["actual_unique_tx_net_usd"]
    # Total unique route net exactly equals actual unique tx net
    assert overall_stats["total_basis_known_net_usd"] == dc_info["actual_unique_tx_net_usd"]


def test_leave_top_bin_and_degeneration():
    """Verify n < 5 bin degeneration flagging and leave-top-bin retention math."""
    meta, txs, _ = load_basis_data(DEFAULT_BASIS_PATH)
    segments_meta, total_hours, _ = parse_metadata_segments(meta)
    _, routes = analyze_route_recurrence(txs, segments_meta, total_hours)

    for r in routes.values():
        # Check leave top bin math
        if r["known_net_usd"] > Decimal("0"):
            assert r["leave_top_bin_net_usd"] <= r["known_net_usd"]
            assert r["leave_top_bin_net_usd"] + r["top_bin_net_usd"] == r["known_net_usd"]

        # Check bin degeneration flags
        for s_id, s_info in r["seg_details"].items():
            if s_info["tx_count"] < 5:
                assert s_info["is_degenerate"] is True
            else:
                assert s_info["is_degenerate"] is False


def test_diagnostic_cohorts_metrics():
    """Verify diagnostic cohorts (observed_from <= 1/2/5 and tx >= 5) properties."""
    meta, txs, _ = load_basis_data(DEFAULT_BASIS_PATH)
    segments_meta, total_hours, _ = parse_metadata_segments(meta)
    overall_stats, routes = analyze_route_recurrence(txs, segments_meta, total_hours)
    cohorts = evaluate_diagnostic_cohorts(routes, overall_stats, total_hours)

    c1 = cohorts["cohort_from_le_1"]
    c2 = cohorts["cohort_from_le_2"]
    c5 = cohorts["cohort_from_le_5"]

    assert c1["matched_route_count"] == 13
    assert c2["matched_route_count"] == 24
    assert c5["matched_route_count"] == 178

    assert c1["total_cohort_tx_count"] == 92
    assert c1["degenerate_routes_count"] == 8  # 8 out of 13 have all bins n < 5

    # Degeneration must be explicitly calculated and reported
    assert c1["degenerate_routes_pct"] > Decimal("50")
    assert "Degenerate route ratio" in c1["dynamic_cohort_verdict"]

    # Verify sorting by known_net_per_hour descending
    for c in [c1, c2, c5]:
        rates = [r["known_net_per_hour"] for r in c["routes"]]
        assert rates == sorted(rates, reverse=True)


def test_seed_routes_audit():
    """Verify 7 seed candidate routes audit against historical basis."""
    meta, txs, _ = load_basis_data(DEFAULT_BASIS_PATH)
    _, total_hours, _ = parse_metadata_segments(meta)
    seed_audit = audit_seed_routes(DEFAULT_OLD_SEVEN_ROUTES_PATH, txs, total_hours)

    assert seed_audit["total_seed_plans"] == 7
    plans = seed_audit["plans"]

    plan_by_seq = {p["seq"]: p for p in plans}
    # Seq 4, 5, 6 should have 0 exact matches and 0 reversed matches
    for s in [4, 5, 6]:
        assert plan_by_seq[s]["exact_matches"]["count"] == 0
        assert plan_by_seq[s]["reversed_matches"]["count"] == 0
        assert "Absence in historical 20h basis does NOT constitute proof of zero competition" in plan_by_seq[s]["dynamic_verdict"]

    # Seq 7 should have 0 exact matches, 1 reversed match
    assert plan_by_seq[7]["exact_matches"]["count"] == 0
    assert plan_by_seq[7]["reversed_matches"]["count"] == 1
    assert "Directional mismatch exists" in plan_by_seq[7]["dynamic_verdict"]

    # Seq 13, 14 should have 11 exact matches, 30 reversed matches
    assert plan_by_seq[13]["exact_matches"]["count"] == 11
    assert plan_by_seq[13]["reversed_matches"]["count"] == 30

    # Seq 16 should have 3 exact matches, 4 reversed matches
    assert plan_by_seq[16]["exact_matches"]["count"] == 3
    assert plan_by_seq[16]["reversed_matches"]["count"] == 4


def test_dynamic_verdicts_are_not_hardcoded():
    """Verify that verdicts are dynamically formed from variable values."""
    meta, txs, _ = load_basis_data(DEFAULT_BASIS_PATH)
    segments_meta, total_hours, gaps = parse_metadata_segments(meta)
    overall_stats, routes = analyze_route_recurrence(txs, segments_meta, total_hours)
    cohorts = evaluate_diagnostic_cohorts(routes, overall_stats, total_hours)
    seed_audit = audit_seed_routes(DEFAULT_OLD_SEVEN_ROUTES_PATH, txs, total_hours)
    counterexamples = compile_counterexamples_and_audits(txs, segments_meta, gaps, {"duplicate_tx_conflicts": 0, "status_distribution": {"CONFIRMED": 6610, "CONFIRMED_SINK": 5793}, "null_net_count": 149, "non_finite_count": 0, "duplicate_conflict_details": []}, routes)

    delivery = generate_worker_delivery(overall_stats, cohorts, seed_audit, counterexamples, {}, gaps)

    # Check delivery has author worker
    assert delivery["author"] == "worker"
    assert delivery["negative_findings_policy"] == "NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING"

    # Check verdict string contains calculated numbers
    assert "8/13" in delivery["recurrence_hypothesis_verdict"]
    assert "61.54%" in delivery["recurrence_hypothesis_verdict"]
    assert "38.49%" in delivery["recurrence_hypothesis_verdict"]
    assert "Negative finding accepted" in delivery["recurrence_hypothesis_verdict"]


def test_full_pipeline_output_generation(tmp_path):
    """Run pipeline to an external temp path and verify output json integrity."""
    results = run_pipeline(
        basis_path=DEFAULT_BASIS_PATH,
        seed_path=DEFAULT_OLD_SEVEN_ROUTES_PATH,
        associations_path=DEFAULT_SEED_ASSOCIATIONS_PATH,
        out_dir=str(tmp_path),
        dry_run=False
    )

    expected_files = [
        "T008_route_recurrence_summary.json",
        "T008_diagnostic_cohorts.json",
        "T008_seed_route_comparison.json",
        "T008_counterexamples.json",
        "worker_delivery.json"
    ]

    for fname in expected_files:
        fpath = os.path.join(tmp_path, fname)
        assert os.path.isfile(fpath), f"Missing output file: {fname}"
        with open(fpath, "r", encoding="utf-8") as f:
            data = json.load(f)
            assert data.get("author") == "worker"
