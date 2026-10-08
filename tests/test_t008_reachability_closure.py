"""
Unit tests for T008 Reachability Closure and Shadow Packets Generator.
Pure offline Mac tests (no network, loopback only).
Verifies:
1. Exact tax key formatting matching Rust TaxCache::lookup.
2. Order tax status resolution (raw OK -> order KNOWN) correcting earlier false UNKNOWN.
3. Tax rejection on missing / invalid rule_version entries.
4. Isolated packet schema: exactly 1 pair, 2 pools, 0 collateral pairs.
5. No mock defaults, V4 bytes32 poolId integrity.
6. Ramses V3 non-standard fee ABI rejection.
7. Hook allowlist and dynamic fee (0x800000) rejection.
8. Sample size degeneracy (<5) detection.
9. Delivery artifacts generation and SHA256 integrity.
"""

import os
import json
import tempfile
import pytest

from tools.chain_census.t008_reachability_closure import (
    build_tax_key,
    evaluate_tax_status,
    inspect_pool_venue_and_kind,
    evaluate_single_route,
    create_isolated_shadow_packet,
    run_full_delivery,
    DEFAULT_ROUTES,
    V4_POOL_MANAGER,
    RAMSES_V3_FACTORY,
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


def test_evaluate_tax_status_known_from_probe_ok():
    """
    Verify that rawprobe with status 'OK', rule_version 1, and valid deficit_bps
    correctly resolves to order tax status KNOWN in Rust engine,
    disproving the earlier false assumption that raw.status must be 'KNOWN'.
    """
    key_c = "0x0bd7d308f8e1639fab988df18a8011f41eacad73|V4_POOLMANAGER|0x8366a39cc670b4001a1121b8f6a443a643e40951"
    key_e = "0x0bd7d308f8e1639fab988df18a8011f41eacad73|V3_POOL|0x8132252bd65e7c03f7b57739e1db1c58d6ee792f"

    tax_results = {
        key_c: {
            "rule_version": 1,
            "deficit_bps": 0.0,
            "status": "OK",
            "probe_status": "OK"
        },
        key_e: {
            "rule_version": 1,
            "deficit_bps": 10.5,
            "status": "OK",
            "probe_status": "OK"
        }
    }

    res = evaluate_tax_status(key_c, key_e, tax_results, 1, 1)
    assert res["order_tax_status"] == "KNOWN"
    assert res["deficit_bps_cheap"] == 0.0
    assert res["deficit_bps_expensive"] == 10.5
    assert res["rejection_reason"] is None


def test_evaluate_tax_status_rejection_negative_cases():
    """
    Verify rejection under various negative conditions:
    1. Missing entry
    2. Rule version mismatch
    3. Null deficit
    """
    key_c = "token|V4_POOLMANAGER|pm"
    key_e = "token|V3_POOL|pool"

    # Case 1: Missing expensive leg
    tax_1 = {key_c: {"rule_version": 1, "deficit_bps": 0.0}}
    res_1 = evaluate_tax_status(key_c, key_e, tax_1, 1, 1)
    assert res_1["order_tax_status"] == "UNKNOWN"
    assert "Expensive: ENTRY_MISSING" in res_1["rejection_reason"]

    # Case 2: Rule version mismatch
    tax_2 = {
        key_c: {"rule_version": 1, "deficit_bps": 0.0},
        key_e: {"rule_version": 2, "deficit_bps": 0.0}
    }
    res_2 = evaluate_tax_status(key_c, key_e, tax_2, 1, 1)
    assert res_2["order_tax_status"] == "UNKNOWN"
    assert "RULE_VERSION_MISMATCH" in res_2["rejection_reason"]

    # Case 3: Deficit bps null
    tax_3 = {
        key_c: {"rule_version": 1, "deficit_bps": None},
        key_e: {"rule_version": 1, "deficit_bps": 0.0}
    }
    res_3 = evaluate_tax_status(key_c, key_e, tax_3, 1, 1)
    assert res_3["order_tax_status"] == "UNKNOWN"
    assert "DEFICIT_BPS_NULL" in res_3["rejection_reason"]


def test_pool_venue_and_kind_detection():
    v4_meta = {"is_v4": True, "protocol_family": "uniswap_v4"}
    ven, kind, rec, rule = inspect_pool_venue_and_kind("0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e", v4_meta)
    assert ven == "uniswap_v4"
    assert kind == "V4_POOLMANAGER"
    assert rec == V4_POOL_MANAGER.lower()
    assert rule == 1

    v3_meta = {"is_v3": True, "protocol_family": "uniswap_v3"}
    p3_addr = "0x8132252bd65e7c03f7b57739e1db1c58d6ee792f"
    ven, kind, rec, rule = inspect_pool_venue_and_kind(p3_addr, v3_meta)
    assert ven == "uniswap_v3"
    assert kind == "V3_POOL"
    assert rec == p3_addr.lower()
    assert rule == 1

    v2_meta = {"is_v2": True, "protocol_family": "other_v2"}
    p2_addr = "0xec63725edbc13d1a931fd3b37d284b71d1037f01"
    ven, kind, rec, rule = inspect_pool_venue_and_kind(p2_addr, v2_meta)
    assert ven == "v2_pair"
    assert kind == "V2_PAIR"
    assert rec == p2_addr.lower()
    assert rule == 1


def test_isolated_shadow_packet_schema():
    """
    Test creating an isolated shadow packet and assert:
    - pair_index has exactly 1 entry
    - pools dictionary has exactly 2 entries matching the pair
    - pool_whitelist has exactly 2 entries
    - tax_cache has exact keys
    - no collateral pairs introduced
    """
    route_raw = DEFAULT_ROUTES[0] # T018 Route 1 (V4 + V3)
    p_c = route_raw["pool_cheap"].lower()
    p_e = route_raw["pool_expensive"].lower()

    mock_pool_reg = {
        p_c: {
            "address": p_c,
            "is_v4": True,
            "fee": 100,
            "token0": "0x0000000000000000000000000000000000000000",
            "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "hooks": "0x0000000000000000000000000000000000000000"
        },
        p_e: {
            "address": p_e,
            "is_v3": True,
            "fee": 140,
            "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "factory": "0xaa5865dc"
        }
    }

    key_c = build_tax_key(route_raw["base_token"], "V4_POOLMANAGER", V4_POOL_MANAGER)
    key_e = build_tax_key(route_raw["base_token"], "V3_POOL", p_e)

    mock_tax_results = {
        key_c: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
        key_e: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"}
    }

    eval_res = evaluate_single_route(
        route_raw=route_raw,
        pool_registry=mock_pool_reg,
        baseline_watchlist_pools={p_c, p_e},
        pool_whitelist_set={p_c, p_e},
        tax_results=mock_tax_results,
        hook_allowlist=set(),
        unsupported_v3_factories=set(),
        unsupported_v3_pools=set()
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
        f_hashes = create_isolated_shadow_packet(eval_res, tmp_dir, {"locked_param": True})

        # Check watchlist
        with open(os.path.join(tmp_dir, "watchlist.json")) as f:
            wl = json.load(f)
        assert len(wl["pair_index"]) == 1
        assert len(wl["pair_index"][0]["pools"]) == 2
        assert set(wl["pair_index"][0]["pools"]) == {p_c, p_e}
        assert len(wl["pools"]) == 2
        assert set(wl["pools"].keys()) == {p_c, p_e}

        # Check pool_whitelist
        with open(os.path.join(tmp_dir, "pool_whitelist.json")) as f:
            pwl = json.load(f)
        assert len(pwl) == 2
        assert set(pwl) == {p_c, p_e}

        # Check tax_cache
        with open(os.path.join(tmp_dir, "tax_cache.json")) as f:
            tc = json.load(f)
        assert set(tc["tax_results"].keys()) == {key_c, key_e}


def test_ramses_rejection_negative_case():
    """
    Verify Ramses V3 pool is rejected from standard V3 ABI classification.
    """
    route_raw = DEFAULT_ROUTES[7] # Proposal 4: V3 + Ramses V3
    p_c = route_raw["pool_cheap"].lower()
    p_e = route_raw["pool_expensive"].lower()

    mock_pool_reg = {
        p_c: {"address": p_c, "is_v3": True, "fee": 3000, "factory": "0x1f7d7550"},
        p_e: {"address": p_e, "is_v3": True, "fee": 10000, "factory": RAMSES_V3_FACTORY}
    }

    eval_res = evaluate_single_route(
        route_raw=route_raw,
        pool_registry=mock_pool_reg,
        baseline_watchlist_pools={p_c, p_e},
        pool_whitelist_set={p_c, p_e},
        tax_results={},
        hook_allowlist=set(),
        unsupported_v3_factories=set(),
        unsupported_v3_pools=set()
    )

    assert eval_res["reachability_category"] == "BLOCKED_RAMSES_ABI"
    assert any("Ramses V3 pool requires non-standard fee ABI adapter" in b for b in eval_res["blockers"])


def test_dynamic_fee_hook_rejection():
    """
    Verify that dynamic fee (0x800000) or unverified hook triggers rejection.
    """
    route_raw = DEFAULT_ROUTES[4] # Proposal 1: V4 dynamic fee hook + V2
    p_c = route_raw["pool_cheap"].lower()
    p_e = route_raw["pool_expensive"].lower()

    mock_pool_reg = {
        p_c: {"address": p_c, "is_v4": True, "fee": 8388608, "hooks": "0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544"},
        p_e: {"address": p_e, "is_v2": True, "factory": "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"}
    }

    eval_res = evaluate_single_route(
        route_raw=route_raw,
        pool_registry=mock_pool_reg,
        baseline_watchlist_pools=set(),
        pool_whitelist_set={p_e},
        tax_results={},
        hook_allowlist=set(),
        unsupported_v3_factories=set(),
        unsupported_v3_pools=set()
    )

    assert eval_res["reachability_category"] == "BLOCKED_HOOK_OR_DYNAMIC_FEE"
    assert any("V4 dynamic fee (0x800000) strictly prohibited" in b for b in eval_res["blockers"])


def test_degeneracy_detection():
    """
    Verify that routes with historical sample size n < 5 are flagged as DEGENERATE.
    """
    route_raw = DEFAULT_ROUTES[1] # T018 Route 2 with n=1
    p_c = route_raw["pool_cheap"].lower()
    p_e = route_raw["pool_expensive"].lower()

    mock_pool_reg = {
        p_c: {"address": p_c, "is_v3": True, "fee": 3000, "factory": "0xaa5865dc"},
        p_e: {"address": p_e, "is_v3": True, "fee": 10000, "factory": "0x1f7d7550"}
    }
    key_c = build_tax_key(route_raw["base_token"], "V3_POOL", p_c)
    key_e = build_tax_key(route_raw["base_token"], "V3_POOL", p_e)
    mock_tax_results = {
        key_c: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"},
        key_e: {"rule_version": 1, "deficit_bps": 0.0, "status": "OK"}
    }

    eval_res = evaluate_single_route(
        route_raw=route_raw,
        pool_registry=mock_pool_reg,
        baseline_watchlist_pools={p_c, p_e},
        pool_whitelist_set={p_c, p_e},
        tax_results=mock_tax_results,
        hook_allowlist=set(),
        unsupported_v3_factories=set(),
        unsupported_v3_pools=set()
    )

    assert eval_res["is_degenerate"] is True
    assert "Sample size n=1 < 5, deemed DEGENERATE" in eval_res["degeneracy_reason"]


def test_full_delivery_generation():
    """
    Test running the full delivery generator into a temp dir and verifying all output files.
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        deliv = run_full_delivery(tmp_dir)

        assert os.path.exists(os.path.join(tmp_dir, "targets.json"))
        assert os.path.exists(os.path.join(tmp_dir, "shadow_packets"))
        assert os.path.exists(os.path.join(tmp_dir, "REPORT_CN.md"))
        assert os.path.exists(os.path.join(tmp_dir, "input_manifest.json"))
        assert os.path.exists(os.path.join(tmp_dir, "delivery.json"))

        # Verify input manifest 54MB node reference
        with open(os.path.join(tmp_dir, "input_manifest.json")) as f:
            manifest = json.load(f)
        assert manifest["node_54mb_pair_persistence_reference"]["sha256"] == NODE_PAIR_PERSISTENCE_SHA256
        assert manifest["node_54mb_pair_persistence_reference"]["node_path"] == NODE_PAIR_PERSISTENCE_PATH
        assert manifest["node_54mb_pair_persistence_reference"]["mac_downloaded"] is False

        # Verify delivery status
        assert deliv["status"] == "DELIVERED_STAGED_NOT_RUN"
        assert deliv["execution_state"] == "NOT_RUN"
        assert len(deliv["shadow_packets"]) == 10
