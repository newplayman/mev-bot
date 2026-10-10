import os
import json
import csv
import hashlib
import pytest

REPAIR1_RESULT_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g020/G021-accepted"
MAIN_REPORT = "docs/onchain-research/gen/G020_G011_REMAINDER_CN.md"
DETAILS_DOC = "docs/onchain-research/gen/G020_CANDIDATE_DETAILS_CN.md"

def test_repair1_result_files_exist_and_non_empty():
    expected_files = [
        "source_matrix.json",
        "source_matrix.csv",
        "candidate_economics.json",
        "candidate_economics.csv"
    ]
    for filename in expected_files:
        path = os.path.join(REPAIR1_RESULT_DIR, filename)
        assert os.path.isfile(path), f"Missing expected output file: {path}"
        assert os.path.getsize(path) > 100, f"File unexpectedly small: {path}"

def test_source_matrix_shas_match_actual_file_bytes():
    sm_path = os.path.join(REPAIR1_RESULT_DIR, "source_matrix.json")
    with open(sm_path, "r", encoding="utf-8") as f:
        matrix = json.load(f)
        
    for row in matrix:
        name = row["name"]
        sf = row.get("source_file")
        sf_sha = row.get("snapshot_sha256")
        
        if sf:
            assert os.path.isfile(sf), f"Source file does not exist on disk for {name}: {sf}"
            with open(sf, "rb") as fp:
                actual_sha = hashlib.sha256(fp.read()).hexdigest()
            assert actual_sha == sf_sha, (
                f"Audit failed for {name}: snapshot_sha256 in matrix ({sf_sha}) "
                f"differs from actual saved bytes SHA ({actual_sha})"
            )
        else:
            # Must be an explicit honest non-hash status, not an invented 64-char hex string
            assert sf_sha in ("UNVERIFIABLE_DNS_TIMEOUT", "UNVERIFIED_NOT_FETCHED"), (
                f"Unexpected snapshot_sha256 for candidate without source file {name}: {sf_sha}"
            )

def test_onchain_rpc_raw_bytes_and_unverified_discipline():
    sm_path = os.path.join(REPAIR1_RESULT_DIR, "source_matrix.json")
    with open(sm_path, "r", encoding="utf-8") as f:
        matrix = json.load(f)
        
    for row in matrix:
        name = row["name"]
        rf = row.get("raw_rpc_response_file")
        rf_sha = row.get("raw_rpc_response_sha256")
        code_hash = row.get("onchain_code_hash")
        v_status = row.get("contract_verified_status")
        
        if rf:
            assert os.path.isfile(rf), f"Raw RPC response file missing for {name}: {rf}"
            with open(rf, "rb") as fp:
                actual_rf_sha = hashlib.sha256(fp.read()).hexdigest()
            assert actual_rf_sha == rf_sha, (
                f"Raw RPC file SHA mismatch for {name}: matrix ({rf_sha}) vs file ({actual_rf_sha})"
            )
            # Contract bytecode presence does not prove identity/role/proxy
            assert "BYTECODE_PRESENT_ONLY" in v_status, (
                f"Probed contract {name} must declare BYTECODE_PRESENT_ONLY with caveats"
            )
        else:
            assert rf_sha == "UNVERIFIED_NOT_PROBED", (
                f"Unprobed contract {name} must have raw_rpc_response_sha256 as UNVERIFIED_NOT_PROBED"
            )
            assert code_hash == "UNVERIFIED_NOT_PROBED", (
                f"Unprobed contract {name} must have onchain_code_hash as UNVERIFIED_NOT_PROBED"
            )
            assert v_status == "UNVERIFIED_NOT_PROBED", (
                f"Unprobed contract {name} must have contract_verified_status as UNVERIFIED_NOT_PROBED"
            )

def test_date_eligibility_not_based_on_defillama_listed_at():
    sm_path = os.path.join(REPAIR1_RESULT_DIR, "source_matrix.json")
    with open(sm_path, "r", encoding="utf-8") as f:
        matrix = json.load(f)
        
    in_window_count = 0
    unknown_count = 0
    comparator_count = 0
    
    for row in matrix:
        name = row["name"]
        elig = row.get("window_eligibility")
        launch_date = row.get("verified_launch_date")
        
        # Spec forbids using DefiLlama listedAt as launch proof
        assert elig != "IN_WINDOW_VERIFIED", (
            f"Candidate {name} claimed IN_WINDOW_VERIFIED without official primary launch proof!"
        )
        
        if elig == "WINDOW_ELIGIBILITY_UNKNOWN":
            unknown_count += 1
            assert launch_date == "UNKNOWN", f"{name} must have verified_launch_date=UNKNOWN"
        elif elig == "OLD_MECHANISM_COMPARATOR":
            comparator_count += 1
        else:
            pytest.fail(f"Unexpected eligibility tag: {elig} for {name}")
            
    assert unknown_count == 8, f"Expected 8 WINDOW_ELIGIBILITY_UNKNOWN, got {unknown_count}"
    assert comparator_count == 3, f"Expected 3 OLD_MECHANISM_COMPARATOR, got {comparator_count}"
    assert len(matrix) == 11, f"Expected exactly 11 candidates, got {len(matrix)}"

def test_economic_infra_costs_not_zero_and_reachable_net_unknown():
    ce_path = os.path.join(REPAIR1_RESULT_DIR, "candidate_economics.json")
    with open(ce_path, "r", encoding="utf-8") as f:
        econ = json.load(f)
        
    for row in econ:
        name = row["name"]
        data_cost = row.get("g015_data_access_cost", "")
        exec_cost = row.get("g015_execution_infra_cost", "")
        total_cost = row.get("g015_total_infra_cost", "")
        net_str = row.get("g015_reachable_net", "")
        
        # Only data access is known free; execution and total infra are UNKNOWN (not 0)
        assert "$0" in data_cost or "Free" in data_cost, f"Data access should be free for {name}"
        assert exec_cost == "UNKNOWN" or "UNKNOWN" in exec_cost, (
            f"Execution infra cost for {name} cannot be claimed as $0/month; must be UNKNOWN"
        )
        assert total_cost == "UNKNOWN", (
            f"Total infra cost for {name} cannot be claimed as $0/month; must be UNKNOWN"
        )
        assert "UNKNOWN" in net_str, (
            f"Reachable net for {name} must disclose UNKNOWN, not assert 0 or fabricated positive"
        )

def test_rejection_of_unsupported_blanket_abandons():
    ce_path = os.path.join(REPAIR1_RESULT_DIR, "candidate_economics.json")
    with open(ce_path, "r", encoding="utf-8") as f:
        econ = {row["name"]: row for row in json.load(f)}
        
    # 1. CoW AMM cannot be blanket abandoned across all roles
    cow = econ.get("Balancer CoW AMM", {})
    assert "ABANDON" not in cow.get("g015_tier", "").split()[0], (
        "CoW AMM cannot have a blanket overall ABANDON tier; must be role-specific qualification"
    )
    
    # 2. Lode Markets does not assert "专用 Builder 排他"
    lode = econ.get("Lode Markets", {})
    assert "privileged builders" not in lode.get("g015_competition_and_limitations", ""), (
        "Lode cannot assert builder exclusivity given primary doc states 'no privileged builders'"
    )
    assert lode.get("g015_tier") == "LOW_COST_STANDBY" or "LOW_COST_STANDBY" in lode.get("g015_tier")
    
    # 3. Dinari is role-specific gating (anonymous bot abandoned, compliant user standby)
    dinari = econ.get("Dinari dShares", {})
    assert "LOW_COST_STANDBY" in dinari.get("g015_tier")
    assert "KYC" in dinari.get("our_access_and_constraints")
    
    # 4. PancakeSwap X is not blanket abandoned without primary solver docs
    pcs = econ.get("PancakeSwap X", {})
    assert "LOW_COST_STANDBY" in pcs.get("g015_tier")
    
    # 5. Catch Exchange does not assert "5% risk-free redemption arb"
    catch = econ.get("Catch Exchange", {})
    assert "5% risk-free" not in catch.get("returns_and_net_profit", "")

def test_report_line_counts_and_structure():
    assert os.path.isfile(MAIN_REPORT), f"Missing main report: {MAIN_REPORT}"
    with open(MAIN_REPORT, "r", encoding="utf-8") as f:
        lines = f.readlines()
    assert len(lines) <= 40, f"Main report line count {len(lines)} exceeds hard limit of 40 lines!"
    
    assert os.path.isfile(DETAILS_DOC), f"Missing details doc: {DETAILS_DOC}"
    with open(DETAILS_DOC, "r", encoding="utf-8") as f:
        details_content = f.read()
    assert "Evidence Coverage Table" in details_content, "Missing Evidence Coverage Table in details doc"
    assert "UNKNOWN" in details_content, "Details doc must disclose UNKNOWN items explicitly"
