"""
Comprehensive Unit Tests for T008 Reachability Closure and Isolated Shadow Packets (Attempt 2).
Pure offline Mac tests (no network, loopback only).
Verifies:
1. Dynamic ranking flips with data (no hardcoded top table).
2. STATIC_INPUT_READY does NOT certify runtime (runtime_status must remain NOT_RUN).
3. pair-stub cannot be run directly by engine and requires stage contract.
4. Missing fields, non-finite (NaN/Inf), negative deficit, and invalid rule_version negative cases.
5. Proposal 2 V2 adapter classification consistency.
6. Proposal 6 multi-blocker (hook, tax, whitelist) dynamic exposure.
7. Exact tax key formatting and Rust lookup logic conformance.
8. Ramses V3 and V4 dynamic fee (0x800000) rejection.
9. Degeneracy detection (historical_n < 5).
10. Full delivery artifacts generation and SHA256 integrity.
"""

import os
import json
import math
import tempfile
import pytest

from tools.chain_census.t008_reachability_closure import (
    build_tax_key,
    check_finite_deficit,
    evaluate_tax_status,
    inspect_pool_venue_and_kind,
    verify_exported_pool_schema,
    evaluate_single_route,
    create_isolated_shadow_packet,
    generate_report_markdown,
    run_full_delivery,
    DEFAULT_ROUTES,
    V4_POOL_MANAGER,
    RAMSES_V3_FACTORY,
    V2_VERIFIED_FACTORY,
    NODE_PAIR_PERSISTENCE_SHA256,
    NODE_PAIR_PERSISTENCE_PATH
)


def test_build_tax_key():
    token = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    pool_v3 = "0x8132252bd65e7c03f7b57739e1db1c58d6ee792f"
    v4_pm = V4_POOL_MANAGER

    key_v3 = build_tax_key(token, "V3_POOL", pool_v3)
    assert key_v3 == f"{token.lower()}|V3_POOL|{pool_v3.lower()}"

    key_v4 = build_tax_key(token, "V4_POOLMANAGER", v4_pm)
    assert key_v4 == f"{token.lower()}|V4_POOLMANAGER|{v4_pm.lower()}"

    key_v2 = build_tax_key(token, "V2_PAIR", pool_v3)
    assert key_v2 == f"{token.lower()}|V2_PAIR|{pool_v3.lower()}"


def test_check_finite_deficit_negative_cases():
    """
    Test all negative branches for deficit_bps validation:
    NaN, Inf, -Inf, negative numbers, non-numeric strings, bool, None.
    """
    # 1. NaN
    val, reason = check_finite_deficit(float("nan"))
    assert val is None
    assert "DEFICIT_BPS_NON_FINITE" in reason

    # 2. Positive Infinity
    val, reason = check_finite_deficit(float("inf"))
    assert val is None
    assert "DEFICIT_BPS_NON_FINITE" in reason

    # 3. Negative Infinity
    val, reason = check_finite_deficit(float("-inf"))
    assert val is None
    assert "DEFICIT_BPS_NON_FINITE" in reason

    # 4. Negative value
    val, reason = check_finite_deficit(-1.5)
    assert val is None
    assert "DEFICIT_BPS_NEGATIVE" in reason

    # 5. Non-numeric string
    val, reason = check_finite_deficit("10.5")
    assert val is None
    assert "DEFICIT_BPS_NOT_NUMERIC" in reason

    # 6. Boolean (which is an int subclass in Python)
    val, reason = check_finite_deficit(True)
    assert val is None
    assert "DEFICIT_BPS_NOT_NUMERIC" in reason

    # 7. None
    val, reason = check_finite_deficit(None)
    assert val is None
    assert reason == "DEFICIT_BPS_NULL"

    # 8. Valid finite non-negative numbers
    val, reason = check_finite_deficit(0.0)
    assert val == 0.0
    assert reason == "OK"

    val, reason = check_finite_deficit(15)
    assert val == 15.0
    assert reason == "OK"


def test_evaluate_tax_status_known_and_rejections():
    """
    Test Rust TaxCache::lookup simulation with probe OK, rule version check, and rejections.
    """
    key_c = "token|V4_POOLMANAGER|pm"
    key_e = "token|V3_POOL|pool"

    # Valid KNOWN case
    valid_tax = {
        key_c: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
        key_e: {"rule_version": 1, "deficit_bps": 12.5, "status": "OK"}
    }
    res = evaluate_tax_status(key_c, key_e, valid_tax, 1, 1)
    assert res["order_tax_status"] == "KNOWN"
    assert res["deficit_bps_cheap"] == 0.0
    assert res["deficit_bps_expensive"] == 12.5
    assert res["rejection_reason"] is None

    # Rejection: NaN in expensive leg
    nan_tax = {
        key_c: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
        key_e: {"rule_version": 1, "deficit_bps": float("nan"), "status": "OK"}
    }
    res_nan = evaluate_tax_status(key_c, key_e, nan_tax, 1, 1)
    assert res_nan["order_tax_status"] == "UNKNOWN"
    assert "DEFICIT_BPS_NON_FINITE" in res_nan["rejection_reason"]

    # Rejection: rule_version mismatch
    rv_tax = {
        key_c: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
        key_e: {"rule_version": 2, "deficit_bps": 0.0, "status": "OK"}
    }
    res_rv = evaluate_tax_status(key_c, key_e, rv_tax, 1, 1)
    assert res_rv["order_tax_status"] == "UNKNOWN"
    assert "RULE_VERSION_MISMATCH" in res_rv["rejection_reason"]


def test_proposal_2_v2_adapter_classification():
    """
    Verify that Proposal 2 (V3 + V2) is dynamically categorized as BLOCKED_V2_ADAPTER
    and NOT erroneously classified as REACHABLE_NOW / 0.0h.
    """
    route_raw = DEFAULT_ROUTES[5] # T008_PROPOSAL_2
    p_c = route_raw["pool_cheap"].lower()
    p_e = route_raw["pool_expensive"].lower()

    mock_pool_reg = {
        p_c: {"pool": p_c, "is_v3": True, "is_v4": False, "fee": 10000, "fee_bps": 100.0, "fee_ok": True, "venue": "uniswap_v3"},
        p_e: {"pool": p_e, "is_v3": False, "is_v4": False, "fee": 0, "fee_bps": 30.0, "fee_ok": True, "venue": "other_v2_factory_0x8bceaa40", "factory": V2_VERIFIED_FACTORY}
    }

    key_c = build_tax_key(route_raw["base_token"], "V3_POOL", p_c)
    key_e = build_tax_key(route_raw["base_token"], "V2_PAIR", p_e)

    mock_tax = {
        key_c: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
        key_e: {"rule_version": 1, "deficit_bps": 100.0, "status": "OK"}
    }

    eval_res = evaluate_single_route(
        route_raw=route_raw,
        pool_registry=mock_pool_reg,
        baseline_watchlist_pools=mock_pool_reg,
        pool_whitelist_set={p_c, p_e},
        tax_results=mock_tax,
        hook_allowlist=set(),
        unsupported_v3_factories=set(),
        unsupported_v3_pools=set()
    )

    assert eval_res["reachability_category"] == "BLOCKED_V2_ADAPTER"
    assert eval_res["tier_group"] == "TIER_2_V2_INTEGRATION_CHECK"
    assert eval_res["input_readiness"] == "STATIC_INPUT_BLOCKED"
    assert eval_res["runtime_status"] == "NOT_RUN"
    assert eval_res["work_estimate_hours"] == 3.0
    assert any("V2_ADAPTER_UNCONFIRMED" in b for b in eval_res["blockers"])


def test_proposal_6_multi_blockers_dynamic_exposure():
    """
    Verify that Proposal 6 dynamically exposes all blockers (hook, tax, whitelist)
    without collapsing into tax-only.
    """
    route_raw = DEFAULT_ROUTES[9] # T008_PROPOSAL_6
    p_c = route_raw["pool_cheap"].lower()
    p_e = route_raw["pool_expensive"].lower()

    # Cheap: V3 (tax missing); Expensive: Hooked V4 (unverified hook, not in whitelist)
    mock_pool_reg = {
        p_c: {"pool": p_c, "is_v3": True, "is_v4": False, "fee": 3000, "fee_bps": 30.0, "fee_ok": True, "venue": "uniswap_v3"},
        p_e: {"pool": p_e, "is_v4": True, "is_v3": False, "fee": 500, "fee_bps": 5.0, "fee_ok": True, "hooks": "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044", "venue": "uniswap_v4"}
    }

    # Only expensive leg has tax, cheap is missing
    key_e = build_tax_key(route_raw["base_token"], "V4_POOLMANAGER", V4_POOL_MANAGER)
    mock_tax = {key_e: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"}}

    eval_res = evaluate_single_route(
        route_raw=route_raw,
        pool_registry=mock_pool_reg,
        baseline_watchlist_pools=mock_pool_reg,
        pool_whitelist_set={p_c}, # p_e not in whitelist
        tax_results=mock_tax,
        hook_allowlist=set(), # 0xe5e7 not in allowlist
        unsupported_v3_factories=set(),
        unsupported_v3_pools=set()
    )

    assert eval_res["reachability_category"] == "BLOCKED_HOOK_OR_DYNAMIC_FEE"
    assert eval_res["input_readiness"] == "STATIC_INPUT_BLOCKED"
    blockers = eval_res["blockers"]

    # Verify ALL three blockers are present
    assert any("TAX_UNRESOLVED" in b for b in blockers)
    assert any("WHITELIST_ABSENT" in b for b in blockers)
    assert any("HOOK_UNVERIFIED" in b for b in blockers)


def test_ranking_flips_dynamically_with_data():
    """
    Verify that route rankings and the generated Top Priority table
    dynamically flip when underlying blocker variables change (proves table is not hardcoded).
    """
    route_a = {
        "id": "ROUTE_ALPHA",
        "origin": "test_alpha",
        "quote_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "base_token": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "pool_cheap": "0x0000000000000000000000000000000000000001",
        "pool_expensive": "0x0000000000000000000000000000000000000002",
        "historical_n": 10,
        "packet_name": "packet_alpha"
    }
    route_b = {
        "id": "ROUTE_BETA",
        "origin": "test_beta",
        "quote_token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "base_token": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "pool_cheap": "0x0000000000000000000000000000000000000003",
        "pool_expensive": "0x0000000000000000000000000000000000000004",
        "historical_n": 10,
        "packet_name": "packet_beta"
    }

    pool_reg = {
        "0x0000000000000000000000000000000000000001": {"pool": "0x0000000000000000000000000000000000000001", "is_v3": True, "is_v4": False, "fee": 500, "fee_bps": 5.0, "fee_ok": True, "venue": "uniswap_v3"},
        "0x0000000000000000000000000000000000000002": {"pool": "0x0000000000000000000000000000000000000002", "is_v3": True, "is_v4": False, "fee": 3000, "fee_bps": 30.0, "fee_ok": True, "venue": "uniswap_v3"},
        "0x0000000000000000000000000000000000000003": {"pool": "0x0000000000000000000000000000000000000003", "is_v3": True, "is_v4": False, "fee": 500, "fee_bps": 5.0, "fee_ok": True, "venue": "uniswap_v3"},
        "0x0000000000000000000000000000000000000004": {"pool": "0x0000000000000000000000000000000000000004", "is_v3": True, "is_v4": False, "fee": 3000, "fee_bps": 30.0, "fee_ok": True, "venue": "uniswap_v3"},
    }

    # State 1: Alpha has valid tax, Beta lacks tax.
    # Expected: Alpha ranked Top 1, Beta ranked Top 2.
    key_a1 = build_tax_key(route_a["base_token"], "V3_POOL", route_a["pool_cheap"])
    key_a2 = build_tax_key(route_a["base_token"], "V3_POOL", route_a["pool_expensive"])
    tax_state1 = {
        key_a1: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
        key_a2: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
    }

    pwl = {route_a["pool_cheap"], route_a["pool_expensive"], route_b["pool_cheap"], route_b["pool_expensive"]}

    ev_a_1 = evaluate_single_route(route_a, pool_reg, pool_reg, pwl, tax_state1, set(), set(), set())
    ev_b_1 = evaluate_single_route(route_b, pool_reg, pool_reg, pwl, tax_state1, set(), set(), set())
    report_1 = generate_report_markdown([ev_a_1, ev_b_1], {})

    assert "| **Top 1** | `ROUTE_ALPHA`" in report_1
    assert "| **Top 2** | `ROUTE_BETA`" in report_1

    # State 2 (Flipped): Invalidate Alpha tax, provide valid tax to Beta.
    # Expected: Beta flips to Top 1, Alpha falls to Top 2!
    key_b1 = build_tax_key(route_b["base_token"], "V3_POOL", route_b["pool_cheap"])
    key_b2 = build_tax_key(route_b["base_token"], "V3_POOL", route_b["pool_expensive"])
    tax_state2 = {
        key_b1: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
        key_b2: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
    }

    ev_a_2 = evaluate_single_route(route_a, pool_reg, pool_reg, pwl, tax_state2, set(), set(), set())
    ev_b_2 = evaluate_single_route(route_b, pool_reg, pool_reg, pwl, tax_state2, set(), set(), set())
    report_2 = generate_report_markdown([ev_a_2, ev_b_2], {})

    assert "| **Top 1** | `ROUTE_BETA`" in report_2
    assert "| **Top 2** | `ROUTE_ALPHA`" in report_2


def test_static_input_ready_does_not_certify_runtime():
    """
    Verify that even when a route has all inputs ready (STATIC_INPUT_READY),
    runtime_status remains strictly NOT_RUN, and work_estimate_hours is never 0[0,0] "instant use".
    """
    route_raw = DEFAULT_ROUTES[6] # T008_PROPOSAL_3 (V4/V4 nonhook)
    p_c = route_raw["pool_cheap"].lower()
    p_e = route_raw["pool_expensive"].lower()

    mock_pool_reg = {
        p_c: {"pool": p_c, "is_v4": True, "is_v3": False, "fee": 270, "fee_bps": 2.7, "fee_ok": True, "venue": "uniswap_v4"},
        p_e: {"pool": p_e, "is_v4": True, "is_v3": False, "fee": 700, "fee_bps": 7.0, "fee_ok": True, "venue": "uniswap_v4"}
    }
    key_pm = build_tax_key(route_raw["base_token"], "V4_POOLMANAGER", V4_POOL_MANAGER)
    mock_tax = {key_pm: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"}}

    eval_res = evaluate_single_route(
        route_raw=route_raw,
        pool_registry=mock_pool_reg,
        baseline_watchlist_pools=mock_pool_reg,
        pool_whitelist_set={p_c, p_e},
        tax_results=mock_tax,
        hook_allowlist=set(),
        unsupported_v3_factories=set(),
        unsupported_v3_pools=set()
    )

    assert eval_res["input_readiness"] == "STATIC_INPUT_READY"
    assert eval_res["runtime_status"] == "NOT_RUN"
    assert "fully executable" not in eval_res["dynamic_verdict"].lower()
    assert eval_res["work_estimate_hours"] > 0.0 # Must NOT be 0[0,0] instant use
    assert eval_res["work_confidence_interval"] != "[0.0, 0.0] hours"


def test_pair_persistence_stub_cannot_run_directly():
    """
    Verify that pair_persistence.json in shadow packet is an explicit reference stub
    and cannot be loaded as a valid PairPersistenceTable.
    """
    route_raw = DEFAULT_ROUTES[0]
    eval_res = {
        "route_id": "TEST_ROUTE",
        "origin": "test_origin",
        "pair": ["0xbase", "0xquote"],
        "pool_cheap": {"address": "0xpool1"},
        "pool_expensive": {"address": "0xpool2"},
        "tax_evaluation": {"entry_present_cheap": False, "entry_present_expensive": False, "order_tax_status": "UNKNOWN"},
        "raw_metadata_cheap": {"pool": "0xpool1", "is_v3": True, "is_v4": False, "fee_bps": 30.0, "fee_ok": True},
        "raw_metadata_expensive": {"pool": "0xpool2", "is_v3": True, "is_v4": False, "fee_bps": 30.0, "fee_ok": True},
        "input_readiness": "STATIC_INPUT_BLOCKED",
        "runtime_status": "NOT_RUN",
        "execution_qualification": "BLOCKED_PENDING_INPUT_REMEDIATION",
        "reachability_category": "BLOCKED_TAX_KEY_MISSING",
        "tier_group": "TIER_3_TAX_PROBE_NEEDED",
        "work_estimate_hours": 1.5,
        "work_confidence_interval": "[1.0, 3.0] hours",
        "is_degenerate": False,
        "dynamic_verdict": "VERDICT_STATIC_BLOCKED",
        "blockers": ["TAX_UNRESOLVED"]
    }

    with tempfile.TemporaryDirectory() as tmp_dir:
        create_isolated_shadow_packet(eval_res, tmp_dir, {})

        pp_file = os.path.join(tmp_dir, "pair_persistence.json")
        with open(pp_file) as f:
            pp_data = json.load(f)

        assert pp_data["status"] == "REFERENCE_STUB_CANNOT_RUN_DIRECTLY"
        assert pp_data["reference_sha256"] == NODE_PAIR_PERSISTENCE_SHA256
        assert pp_data["reference_node_path"] == NODE_PAIR_PERSISTENCE_PATH

        # Verify STAGE_CONTRACT.json is created
        sc_file = os.path.join(tmp_dir, "STAGE_CONTRACT.json")
        assert os.path.exists(sc_file)
        with open(sc_file) as f:
            sc_data = json.load(f)
        assert sc_data["pair_persistence_stage_protocol"]["runtime_direct_executable"] is False
        assert len(sc_data["pair_persistence_stage_protocol"]["node_three_stage_steps"]) == 3


def test_schema_gap_detection():
    """
    Verify that missing required ExportedPool fields triggers PREPARE_ONLY_SCHEMA_GAP.
    """
    p_addr = "0x0000000000000000000000000000000000000001"
    raw_meta = {
        "pool": p_addr,
        # missing fee_bps, fee_ok, is_v3, is_v4
    }
    missing = verify_exported_pool_schema(p_addr, raw_meta)
    assert set(missing) == {"fee_bps", "fee_ok", "is_v3", "is_v4"}


def test_degeneracy_detection():
    """
    Verify that sample size n < 5 is flagged DEGENERATE.
    """
    route_raw = DEFAULT_ROUTES[1] # n = 1
    p_c = route_raw["pool_cheap"].lower()
    p_e = route_raw["pool_expensive"].lower()

    mock_pool_reg = {
        p_c: {"pool": p_c, "is_v3": True, "is_v4": False, "fee": 3000, "fee_bps": 30.0, "fee_ok": True, "venue": "uniswap_v3"},
        p_e: {"pool": p_e, "is_v3": True, "is_v4": False, "fee": 10000, "fee_bps": 100.0, "fee_ok": True, "venue": "uniswap_v3"}
    }
    key_c = build_tax_key(route_raw["base_token"], "V3_POOL", p_c)
    key_e = build_tax_key(route_raw["base_token"], "V3_POOL", p_e)
    mock_tax = {
        key_c: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
        key_e: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"}
    }

    eval_res = evaluate_single_route(
        route_raw=route_raw,
        pool_registry=mock_pool_reg,
        baseline_watchlist_pools=mock_pool_reg,
        pool_whitelist_set={p_c, p_e},
        tax_results=mock_tax,
        hook_allowlist=set(),
        unsupported_v3_factories=set(),
        unsupported_v3_pools=set()
    )

    assert eval_res["is_degenerate"] is True
    assert "DEGENERATE" in eval_res["degeneracy_reason"]


def test_ramses_and_dynamic_fee_rejection():
    """
    Verify that Ramses V3 pool requires ABI adapter, and V4 dynamic fee (0x800000) is barred.
    """
    # 1. Ramses
    route_ramses = DEFAULT_ROUTES[7] # Proposal 4: V3 + Ramses V3
    p_c = route_ramses["pool_cheap"].lower()
    p_e = route_ramses["pool_expensive"].lower()

    pool_reg_ramses = {
        p_c: {"pool": p_c, "is_v3": True, "is_v4": False, "fee": 3000, "fee_bps": 30.0, "fee_ok": True, "venue": "uniswap_v3"},
        p_e: {"pool": p_e, "is_v3": True, "is_v4": False, "fee": 10000, "fee_bps": 100.0, "fee_ok": True, "venue": "ramses_v3", "factory": RAMSES_V3_FACTORY}
    }
    key_c = build_tax_key(route_ramses["base_token"], "V3_POOL", p_c)
    key_e = build_tax_key(route_ramses["base_token"], "V3_POOL", p_e)
    mock_tax = {
        key_c: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
        key_e: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"}
    }
    ev_ramses = evaluate_single_route(route_ramses, pool_reg_ramses, pool_reg_ramses, {p_c, p_e}, mock_tax, set(), set(), set())
    assert ev_ramses["reachability_category"] == "BLOCKED_RAMSES_ABI"
    assert any("RAMSES_ABI_REQUIRED" in b for b in ev_ramses["blockers"])

    # 2. V4 Dynamic fee (0x800000 = 8388608)
    route_dyn = DEFAULT_ROUTES[4] # Proposal 1: V4 hook dynamic fee + V2
    p_c_dyn = route_dyn["pool_cheap"].lower()
    p_e_dyn = route_dyn["pool_expensive"].lower()

    pool_reg_dyn = {
        p_c_dyn: {"pool": p_c_dyn, "is_v4": True, "is_v3": False, "fee": 8388608, "fee_bps": 0.0, "fee_ok": False, "venue": "uniswap_v4", "hooks": "0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544"},
        p_e_dyn: {"pool": p_e_dyn, "is_v3": False, "is_v4": False, "fee": 0, "fee_bps": 30.0, "fee_ok": True, "venue": "v2_pair", "factory": V2_VERIFIED_FACTORY}
    }
    ev_dyn = evaluate_single_route(route_dyn, pool_reg_dyn, pool_reg_dyn, {p_c_dyn, p_e_dyn}, {}, set(), set(), set())
    assert ev_dyn["reachability_category"] == "BLOCKED_HOOK_OR_DYNAMIC_FEE"
    assert any("HOOK_POLICY_BLOCKED" in b for b in ev_dyn["blockers"])


def test_full_delivery_generation_contract():
    """
    Test running the full delivery and verifying all deliverables and contract specifications.
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        deliv = run_full_delivery(tmp_dir)

        assert os.path.exists(os.path.join(tmp_dir, "targets.json"))
        assert os.path.exists(os.path.join(tmp_dir, "shadow_packets"))
        assert os.path.exists(os.path.join(tmp_dir, "REPORT_CN.md"))
        assert os.path.exists(os.path.join(tmp_dir, "input_manifest.json"))
        assert os.path.exists(os.path.join(tmp_dir, "STAGE_CONTRACT.json"))
        assert os.path.exists(os.path.join(tmp_dir, "delivery.json"))

        assert deliv["status"] == "DELIVERED_STAGED_NOT_RUN"
        assert deliv["execution_state"] == "NOT_RUN"
        assert len(deliv["shadow_packets"]) == 10

        # Check report content for dynamic Top table and absence of uncalculated adjectives
        with open(os.path.join(tmp_dir, "REPORT_CN.md")) as f:
            report_text = f.read()

        assert "## 二、动态 Top 工程优先级排序表（由判据变量实时计算）" in report_text
        assert "STATIC_INPUT_READY" in report_text
        assert "NOT_RUN" in report_text
        assert "[DEGENERATE]" in report_text

