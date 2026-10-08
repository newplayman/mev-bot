"""
Unit and regression tests for T008 Live Engine Config Delivery
验证生成的 t2-node 引擎配置包（5 个单路线独立包 + 2 个联合包）的语法、语义及安全约束。
"""

import os
import json
import hashlib
from decimal import Decimal
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest

from tools.chain_census.t008_live_config_verifier import (
    T008LiveConfigVerifier,
    compute_sha256,
    PAIR_PERSISTENCE_LEGAL_SHA256,
    LEGAL_IMPLEMENTED_PLAN_KEYS,
    FORBIDDEN_UNIMPLEMENTED_PLAN_KEYS,
    REQUIRED_PLAN_KEYS,
)
from tools.chain_census.t008_live_config_generator import classify_sample_count


DELIVERY_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_live_20261008/config_luna_attempt1")


@pytest.fixture(scope="module")
def verifier():
    assert DELIVERY_DIR.exists(), f"Delivery directory does not exist: {DELIVERY_DIR}"
    return T008LiveConfigVerifier(DELIVERY_DIR)


def test_source_files_sha256(verifier):
    source_sha_path = DELIVERY_DIR / "source_sha256.json"
    assert source_sha_path.exists(), "source_sha256.json missing"
    with open(source_sha_path, "r", encoding="utf-8") as f:
        shas = json.load(f)

    # 验证关键源文件哈希非空且长度为 64
    for k, v in shas.items():
        assert len(v) == 64, f"Invalid SHA256 length for {k}: {v}"
        assert all(c in "0123456789abcdef" for c in v), f"Non-hex in sha256 for {k}"


def test_manifest_and_delivery_structure(verifier):
    manifest_path = DELIVERY_DIR / "manifest.json"
    delivery_path = DELIVERY_DIR / "delivery.json"
    assert manifest_path.exists()
    assert delivery_path.exists()

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    with open(delivery_path, "r", encoding="utf-8") as f:
        delivery = json.load(f)

    assert delivery["status"] == "STATIC_CONFIG_CANDIDATE_NO_LIVE"
    assert delivery["live_eligible_overall"] is False
    assert delivery["packages_count"] == 7
    assert len(manifest["single_route_packages"]) == 5
    assert len(manifest["union_packages"]) == 2


@pytest.mark.parametrize(
    "pkg_name,expected_pools,expected_scope,expected_n,is_degenerate",
    [
        ("t018_route_1", 2, "ALREADY_PRESENT", 3, True),
        ("t018_route_2", 2, "ALREADY_PRESENT", 1, True),
        ("t018_route_3", 2, "ALREADY_PRESENT", 2, True),
        ("t018_route_4", 2, "ALREADY_PRESENT", 1, True),
        ("t008_proposal_3", 2, "ADD", 0, True),
    ],
)
def test_single_route_packages(verifier, pkg_name, expected_pools, expected_scope, expected_n, is_degenerate):
    res = verifier.verify_single_route_package(pkg_name)
    assert res["status"] == "VERIFIED_OK"
    assert res["pools_count"] == expected_pools
    assert res["scope_type"] == expected_scope
    assert res["live_eligible"] is False
    assert res["is_degenerate"] == is_degenerate


def test_fee_units_exactness(verifier):
    """验证 fee 单位真实性，特别是 Proposal 3 的 27000 与 70000 pips 绝无误写为 270 或 700"""
    prop3_wl_path = DELIVERY_DIR / "config" / "t008_proposal_3" / "watchlist.json"
    with open(prop3_wl_path, "r", encoding="utf-8") as f:
        wl = json.load(f)

    pools = wl["pools"]
    assert len(pools) == 2

    fees = {pobj["fee"] for pobj in pools.values()}
    fee_bps = {pobj["fee_bps"] for pobj in pools.values()}

    assert 27000 in fees, "Fee 27000 pips missing from proposal 3"
    assert 70000 in fees, "Fee 70000 pips missing from proposal 3"
    assert 270 not in fees, "Fee erroneously scaled to 270"
    assert 700 not in fees, "Fee erroneously scaled to 700"

    assert 270.0 in fee_bps, "fee_bps 270.0 missing from proposal 3"
    assert 700.0 in fee_bps, "fee_bps 700.0 missing from proposal 3"


def test_pair_persistence_reference_integrity(verifier):
    """验证每个配置包中的 pair_persistence.reference.json 真实引用及 SHA256"""
    config_dir = DELIVERY_DIR / "config"
    for sub in config_dir.iterdir():
        if not sub.is_dir():
            continue
        ref_file = sub / "pair_persistence.reference.json"
        assert ref_file.exists(), f"pair_persistence.reference.json missing in {sub}"
        with open(ref_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        assert data["reference_sha256"] == PAIR_PERSISTENCE_LEGAL_SHA256
        assert data["status"] == "REFERENCE_CONTRACT_ONLY_NOT_DIRECT_HASHMAP"
        assert data["byte_size_exact"] == 54230145
        assert data["byte_size_evidence"].endswith("node-final-input-verification.log; historical node verification")


def test_plan_config_strict_mode(verifier):
    """验证所有 plan_config 符合 Rust 引擎 LivePlanConfig::from_json_strict"""
    config_dir = DELIVERY_DIR / "config"
    for sub in config_dir.iterdir():
        if not sub.is_dir():
            continue
        pc_file = sub / "plan_config.json"
        assert pc_file.exists()
        with open(pc_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        for req in REQUIRED_PLAN_KEYS:
            assert req in data, f"Required key '{req}' missing in {sub}"

        for unimpl in FORBIDDEN_UNIMPLEMENTED_PLAN_KEYS:
            assert unimpl not in data, f"Forbidden unimplemented key '{unimpl}' present in {sub}"

        for k in data.keys():
            assert k in LEGAL_IMPLEMENTED_PLAN_KEYS, f"Unknown key '{k}' present in {sub}"


def test_union_packages_and_schema_gap(verifier):
    """验证 Union 包与 Route Allowlist Schema Gap 显式声明"""
    res_b4 = verifier.verify_union_package("union_baseline4")
    assert res_b4["status"] == "VERIFIED_OK"
    assert res_b4["pools_count"] == 8
    assert res_b4["pairs_count"] == 4
    assert res_b4["schema_gap_acknowledged"] is True

    res_top5 = verifier.verify_union_package("union_top5")
    assert res_top5["status"] == "VERIFIED_OK"
    assert res_top5["pools_count"] == 10
    assert res_top5["pairs_count"] == 5
    assert res_top5["schema_gap_acknowledged"] is True

    # 检查 union_meta.json 声明
    top5_meta_path = DELIVERY_DIR / "config" / "union_top5" / "union_meta.json"
    with open(top5_meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)
    assert meta["live_eligible_all"] is False
    assert meta["scope_breakdown"]["ALREADY_PRESENT_count"] == 4
    assert meta["scope_breakdown"]["ADD_count"] == 1
    assert meta["route_allowlist_supported"] is False
    assert meta["deployment_status"] == "DISABLED_UNSUPPORTED_COMBINATION"


@pytest.mark.parametrize("n,expected", [(0, "DEGENERATE"), (1, "DEGENERATE"), (4, "DEGENERATE"), (5, "SUFFICIENT_SAMPLE"), (7, "SUFFICIENT_SAMPLE")])
def test_sample_count_verdict_flips_at_threshold(n, expected):
    assert classify_sample_count(n)["status"] == expected


def test_report_uses_the_same_route_meta_values_as_json(verifier):
    report = (DELIVERY_DIR / "REPORT_CN.md").read_text(encoding="utf-8")
    for result in json.loads((DELIVERY_DIR / "manifest.json").read_text(encoding="utf-8"))["single_route_packages"]:
        meta_path = DELIVERY_DIR / "config" / result["dir_name"] / "route_meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        assert result["historical_sample_n"] == meta["historical_sample_n"]
        assert result["is_degenerate"] == meta["is_degenerate"]
        assert result["dynamic_verdict"] == meta["dynamic_verdict"]
        assert meta["dynamic_verdict"] in report
        assert meta["historical_frequency"].startswith("UNKNOWN;")
    proposal = json.loads((DELIVERY_DIR / "config" / "t008_proposal_3" / "route_meta.json").read_text())
    assert proposal["historical_sample_n"] == 0
    assert proposal["is_degenerate"] is True


def test_union_disabled_and_single_route_cli_matches_parser(verifier):
    report = (DELIVERY_DIR / "APPLY_CONTRACT_CN.md").read_text(encoding="utf-8")
    assert "DISABLED_UNSUPPORTED_COMBINATION" in report
    assert "--pair-persistence <verified-original-pair_persistence.json>" in report
    parser_source = (REPO_ROOT / "rh_engine" / "src" / "runner.rs").read_text(encoding="utf-8")
    for flag in ("watchlist", "tax_cache", "pair_persistence", "pool_whitelist", "plan_config"):
        assert f"pub {flag}:" in parser_source
    assert "pub route_allowlist:" not in parser_source
    assert "pub pair_persistence_file:" not in parser_source
    source_shas = json.loads((DELIVERY_DIR / "sourceSHA.json").read_text())
    from tools.chain_census.t008_live_config_verifier import compute_sha256 as sha256_file
    assert source_shas["rh_engine_runner.rs"] == sha256_file(REPO_ROOT / "rh_engine" / "src" / "runner.rs")
    assert source_shas["rh_engine_main.rs"] == sha256_file(REPO_ROOT / "rh_engine" / "src" / "main.rs")
    delivery = json.loads((DELIVERY_DIR / "delivery.json").read_text())
    from datetime import datetime
    datetime.fromisoformat(delivery["delivery_timestamp_utc"].replace("Z", "+00:00"))
