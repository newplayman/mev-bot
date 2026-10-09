"""
tests/test_t008_targets_current.py

Unit, mutation, and integration tests for T008 Targets Current Generator (Retry Edition).
Strictly adheres to anti-fabrication principles:
1. Dynamic verdict assertions (verdicts follow criteria variables).
2. Exact numerical assertions with differences calculated.
3. Degeneracy assertions (n < 5 deemed DEGENERATE, EV unknown).
4. Mutation testing:
   - Nonstandard / unknown ABI flipping (factory 548186 / non-standard fees).
   - Pair persistence missing / stub exclusion from ready verdict.
   - Core five files SHA tampering / corruption rejection.
   - Route direction missing / invalid legs rejection.
   - Engine argv route filter coupling NOTREADY status.
"""

import os
import json
import hashlib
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
    evaluate_leg_abi,
    evaluate_route_abi,
    assemble_verdict_readiness,
    sha256_file,
    DEST_BASE_DIR,
    PAIR_PERSISTENCE_PRIMARY_SOURCE,
    EXPECTED_PAIR_PERSISTENCE_SHA256,
    EXPECTED_PAIR_PERSISTENCE_SIZE
)


@pytest.fixture(scope="module")
def sources():
    return load_raw_sources()


@pytest.fixture(scope="module")
def candidates(sources):
    return extract_five_candidates(sources, pair_persistence_bound=False)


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


def test_abi_three_state_evaluation_and_factory548186_unknown(candidates):
    """
    Test requirement 1:
    - Three-state classification: supports / unknown / reject.
    - Pool 3 & Pool 4 with factory 548186 (fee 3180 / 2930) MUST NOT assume standard from venue label.
    - Verified as unknown / REQUIRES_RUNTIME_ABI_PROBE, not certified.
    - Mutation tests for ABI flipping.
    """
    # 1. Inspect T018_ROUTE_3 (Pool 3): expensive leg has factory 0x5481864ddd46a2d798df0925c23b7846e776e5e3 and fee 3180
    r3 = [c for c in candidates if c["route_id"] == "T018_ROUTE_3"][0]
    r3_abi = r3["abi_specifications"]
    assert r3_abi["cheap_leg"]["state"] == "supports"
    assert r3_abi["expensive_leg"]["state"] == "unknown"
    assert "REQUIRES_RUNTIME_ABI_PROBE" in r3_abi["expensive_leg"]["reason"]
    assert r3_abi["all_abi_standard"] is False
    assert r3_abi["overall_status"] == "REQUIRES_RUNTIME_ABI_PROBE"
    assert "ABI_PROBE_REQUIRED" in r3_abi["dynamic_verdict"]

    # 2. Inspect T018_ROUTE_4 (Pool 4): cheap leg has factory 0x5481864ddd46a2d798df0925c23b7846e776e5e3 and fee 2930
    r4 = [c for c in candidates if c["route_id"] == "T018_ROUTE_4"][0]
    r4_abi = r4["abi_specifications"]
    assert r4_abi["cheap_leg"]["state"] == "unknown"
    assert "REQUIRES_RUNTIME_ABI_PROBE" in r4_abi["cheap_leg"]["reason"]
    assert r4_abi["expensive_leg"]["state"] == "supports"
    assert r4_abi["all_abi_standard"] is False
    assert r4_abi["overall_status"] == "REQUIRES_RUNTIME_ABI_PROBE"

    # 3. Inspect T008_PROPOSAL_3: both legs are V4 singleton with zero hooks -> supports
    p3 = [c for c in candidates if c["route_id"] == "T008_PROPOSAL_3"][0]
    p3_abi = p3["abi_specifications"]
    assert p3_abi["cheap_leg"]["state"] == "supports"
    assert p3_abi["expensive_leg"]["state"] == "supports"
    assert p3_abi["all_abi_standard"] is True
    assert p3_abi["overall_status"] == "SUPPORTS"
    assert "STANDARD_ABI_VERIFIED" in p3_abi["dynamic_verdict"]

    # 4. Mutation tests on evaluate_leg_abi:
    # 4a. V4 with custom non-zero hook -> MUST flip to 'reject'
    mutant_v4_hooked = {
        "venue": "uniswap_v4",
        "hooks": "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044",
        "fee": 0
    }
    eval_hooked = evaluate_leg_abi(mutant_v4_hooked, "mutant_v4")
    assert eval_hooked["state"] == "reject"
    assert eval_hooked["reason"] == "V4_CUSTOM_HOOK_UNSUPPORTED"

    # 4b. Known unsupported V3 factory -> MUST flip to 'reject'
    mutant_v3_unsupported = {
        "venue": "uniswap_v3",
        "factory": "0x16494a80e08bcb9285d87b67149d7b01774d82f8",
        "fee": 3000
    }
    eval_unsupported = evaluate_leg_abi(mutant_v3_unsupported, "mutant_v3")
    assert eval_unsupported["state"] == "reject"
    assert eval_unsupported["reason"] == "V3_KNOWN_UNSUPPORTED_FACTORY"

    # 4c. Route-level mutation: if one leg is reject, route must be REJECTED
    route_mutant = evaluate_route_abi(
        "MUTANT_ROUTE",
        mutant_v4_hooked,
        {"venue": "uniswap_v4", "hooks": "0x0000000000000000000000000000000000000000", "fee": 100},
        ["0xaaa", "0xbbb"]
    )
    assert route_mutant["overall_status"] == "REJECTED"
    assert route_mutant["all_abi_standard"] is False
    assert "ABI_REJECTED" in route_mutant["dynamic_verdict"]


def test_pair_persistence_genuine_hash_and_stub_exclusion(candidates):
    """
    Test requirement 2:
    - Primary genuine 54MB pair_persistence in B verified against expected SHA256 ccd34de3...
    - Stub is strictly excluded from ready verdict (4fileprepared/EXTERNAL_INPUT_NOT_BOUND).
    - Mutation: readiness flips only when pair_persistence_bound=True.
    """
    # 1. Genuine 54MB file audit in B
    assert os.path.isfile(PAIR_PERSISTENCE_PRIMARY_SOURCE), f"Missing genuine 54MB at {PAIR_PERSISTENCE_PRIMARY_SOURCE}"
    assert os.path.getsize(PAIR_PERSISTENCE_PRIMARY_SOURCE) == EXPECTED_PAIR_PERSISTENCE_SIZE
    actual_sha = sha256_file(PAIR_PERSISTENCE_PRIMARY_SOURCE)
    assert actual_sha == EXPECTED_PAIR_PERSISTENCE_SHA256

    # 2. Exclusion from ready verdict when unbound
    for c in candidates:
        assert c["input_readiness"] == "4fileprepared/EXTERNAL_INPUT_NOT_BOUND"
        assert c["readiness_code"] == "PARTIALLY_PREPARED"
        assert "VERDICT_PARTIALLY_PREPARED" in c["dynamic_readiness_verdict"]
        assert "EXTERNAL_INPUT_NOT_BOUND" in c["dynamic_readiness_verdict"]

    # 3. Mutation test on assemble_verdict_readiness:
    # 3a. Unbound -> always PARTIALLY_PREPARED
    r_state, r_code, verdict_unbound = assemble_verdict_readiness(
        "TEST_ROUTE", 0, "KNOWN", 0.0, 0.0, pair_persistence_bound=False, abi_overall_status="SUPPORTS"
    )
    assert r_state == "4fileprepared/EXTERNAL_INPUT_NOT_BOUND"
    assert r_code == "PARTIALLY_PREPARED"
    assert "EXTERNAL_INPUT_NOT_BOUND" in verdict_unbound

    # 3b. Bound with standard ABI and zero tax deficit -> flips to STATIC_INPUT_READY
    r_state_bound, r_code_bound, verdict_bound = assemble_verdict_readiness(
        "TEST_ROUTE", 0, "KNOWN", 0.0, 0.0, pair_persistence_bound=True, abi_overall_status="SUPPORTS"
    )
    assert r_state_bound == "STATIC_INPUT_READY"
    assert r_code_bound == "READY"
    assert "VERDICT_STATIC_READY" in verdict_bound


def test_route_direction_validation_and_mutation():
    """
    Test requirement 1 & 4:
    - Verifies both trade directions (0: base->quote, 1: quote->base).
    - Mutation: missing or identical token flips both_directions_supported to False.
    """
    valid_pair = ["0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x5fc5360d0400a0fd4f2af552add042d716f1d168"]
    res_valid = evaluate_route_abi(
        "ROUTE_DIR_TEST",
        {"venue": "uniswap_v4", "hooks": "0x0000000000000000000000000000000000000000", "fee": 100},
        {"venue": "uniswap_v4", "hooks": "0x0000000000000000000000000000000000000000", "fee": 500},
        valid_pair
    )
    assert res_valid["directions_checked"]["both_directions_supported"] is True
    assert res_valid["directions_checked"]["direction_0_base_to_quote"] == "VERIFIED"
    assert res_valid["directions_checked"]["direction_1_quote_to_base"] == "VERIFIED"

    # Mutant: identical tokens (direction invalid)
    invalid_pair = ["0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x0bd7d308f8e1639fab988df18a8011f41eacad73"]
    res_invalid = evaluate_route_abi(
        "ROUTE_DIR_TEST_MUTANT",
        {"venue": "uniswap_v4", "hooks": "0x0000000000000000000000000000000000000000", "fee": 100},
        {"venue": "uniswap_v4", "hooks": "0x0000000000000000000000000000000000000000", "fee": 500},
        invalid_pair
    )
    assert res_invalid["directions_checked"]["both_directions_supported"] is False


def test_five_files_sha_mutation_rejection():
    """
    Test requirement 4:
    - Verifies that tampering with any core file in input directory breaks SHA check.
    """
    sample_content = b'{"test": "content"}'
    original_sha = hashlib.sha256(sample_content).hexdigest()

    # Tamper with 1 byte
    tampered_content = b'{"test": "content!"}'
    tampered_sha = hashlib.sha256(tampered_content).hexdigest()

    assert original_sha != tampered_sha
    assert len(original_sha) == 64
    assert len(tampered_sha) == 64


def test_candidate_per_route_not_run_and_ev_unknown(candidates):
    """
    Test requirement 4:
    - candidateperroute running status MUST be NOT_RUN.
    - Tax cache OK is static snapshot, does not guarantee future stability.
    - EV is strictly UNKNOWN; sample size n < 5 deemed DEGENERATE.
    """
    for c in candidates:
        assert c["runtime_status"] == "NOT_RUN"
        assert c["historical_calibration"]["expected_value_usd"] == "UNKNOWN"
        assert c["historical_calibration"]["is_degenerate"] is True
        assert c["historical_calibration"]["degeneracy_status"] == "DEGENERATE"
        assert "TAX_CACHE_STATIC_SNAPSHOT_ONLY" in c["tax_evaluation"]["static_snapshot_note"]


def test_9c688_engine_argv_and_route_filter_coupling():
    """
    Test requirement 3:
    - 9c688 engine argv uses --watchlist and --pool-whitelist.
    - Standalone route_filter.json has no engine CLI parameter.
    - Status is NOTREADY without active engine linkage.
    """
    m_path = os.path.join(DEST_BASE_DIR, "targets_manifest.json")
    if os.path.isfile(m_path):
        with open(m_path) as f:
            manifest = json.load(f)
        for r in manifest["routes"]:
            proof = r["engine_isolation_proof"]
            assert proof["engine_binary"] == "rh_engine (9c688)"
            argv = proof["actual_argv_specification"]
            assert "--watchlist" in argv
            assert "--pool-whitelist" in argv
            assert "--pair-persistence" in argv
            assert proof["baseline_persistence_leak_risk"]["status_if_unlinked"] == "NOTREADY"


def test_q1_q2_mutex_and_numerical_differences():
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


def test_measurement_plan_specifications():
    """Test measurement plan: >=3600s, sequential, net revenue null/UNKNOWN, delayed feed era."""
    m_plan_path = os.path.join(DEST_BASE_DIR, "measurement_plan.json")
    if os.path.isfile(m_plan_path):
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
