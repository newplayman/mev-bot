import os
import json
import pytest
from tools.onchain_research.gen_g023_nhop import (
    compute_sha256,
    classify_hook,
    load_basis,
    load_receipts,
    analyze_dataset,
    extract_sample_cases,
    EXPECTED_BASIS_SHA256
)

BASIS_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl"
P6_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_top50_receipts_complete.jsonl"
P7_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_newpool_receipts.jsonl"

@pytest.fixture(scope="module")
def loaded_data():
    metadata, rows, file_sha = load_basis(BASIS_PATH)
    receipts = load_receipts(P6_PATH, P7_PATH)
    matrix, summary, top_invokers = analyze_dataset(rows, receipts)
    cases = extract_sample_cases(rows, receipts)
    return {
        "metadata": metadata,
        "rows": rows,
        "file_sha": file_sha,
        "receipts": receipts,
        "matrix": matrix,
        "summary": summary,
        "top_invokers": top_invokers,
        "cases": cases
    }

def test_basis_sha256_integrity(loaded_data):
    """Ensure basis file sha256 matches specification exactly."""
    assert loaded_data["file_sha"] == EXPECTED_BASIS_SHA256

def test_metadata_and_window_conservation(loaded_data):
    """Ensure metadata contains 6 segments and exact window duration."""
    meta = loaded_data["metadata"]
    assert meta is not None
    assert meta.get("schema") == "t010-basis-final-six-segments/v1"
    segments = meta.get("segments", [])
    assert len(segments) == 6
    total_sec = sum(s.get("window_seconds", 0) for s in segments)
    assert round(total_sec, 1) == 81514.9
    assert round(total_sec / 3600, 2) == 22.64

def test_denominator_and_status_conservation(loaded_data):
    """Strict denominator conservation: 14458 rows total, split into 7779 CONFIRMED and 6679 SINK."""
    rows = loaded_data["rows"]
    summary = loaded_data["summary"]
    assert len(rows) == 14458
    assert summary["total_rows"] == 14458
    assert summary["validation_status_breakdown"]["CONFIRMED"] == 7779
    assert summary["validation_status_breakdown"]["CONFIRMED_SINK"] == 6679
    assert 7779 + 6679 == 14458

    # Ensure no duplicate tx_hash in basis
    tx_hashes = set(r["tx_hash"] for r in rows)
    assert len(tx_hashes) == 14458

def test_gross_net_null_conservation(loaded_data):
    """Ensure financial totals and null counts match P3 census exactly."""
    summary = loaded_data["summary"]
    fin = summary["global_financials"]
    assert fin["gross_known_count"] == 14278
    assert fin["gross_null_count"] == 180
    assert fin["net_known_count"] == 14278
    assert fin["net_null_count"] == 180
    assert fin["gross_known_count"] + fin["gross_null_count"] == 14458

    assert round(fin["gross_usd_sum"], 2) == 2722.23
    assert round(fin["net_usd_sum"], 2) == 2450.61
    assert round(fin["global_top5_removed_net_usd"], 2) == 2064.16

    legs = summary["leg_distribution"]
    assert legs["2_legs"]["count"] == 6313
    assert round(legs["2_legs"]["net_usd"], 2) == 730.80
    assert legs["3_legs"]["count"] == 6640
    assert round(legs["3_legs"]["net_usd"], 2) == 1584.87
    assert legs["4_legs"]["count"] == 1433
    assert round(legs["4_legs"]["net_usd"], 2) == 125.26
    assert legs["5_legs"]["count"] == 72
    assert round(legs["5_legs"]["net_usd"], 2) == 9.69
    assert legs["4plus_legs"]["count"] == 1505
    assert round(legs["4plus_legs"]["net_usd"], 2) == 134.94

def test_hook_classification_unknown_handling(loaded_data):
    """
    Test hook classification algorithm boundary:
    If touches_hooked is False but pool metadata is missing (None),
    it MUST be classified as UNKNOWN rather than defaulted to nonhook.
    """
    # Synthetic boundary tests
    mock_hooked = {"touches_hooked": True, "pools": ["0x1"], "pool_details": {"0x1": None}}
    assert classify_hook(mock_hooked) == "hook"

    mock_missing = {"touches_hooked": False, "pools": ["0x1", "0x2"], "pool_details": {"0x1": {"status": "RESOLVED"}, "0x2": None}}
    assert classify_hook(mock_missing) == "UNKNOWN"

    mock_clean = {"touches_hooked": False, "pools": ["0x1"], "pool_details": {"0x1": {"status": "RESOLVED", "hooks": "0x0"}}}
    assert classify_hook(mock_clean) == "nonhook"

    # Full dataset check
    h_dist = loaded_data["summary"]["hook_distribution"]
    assert h_dist["hook"] == 3433
    assert h_dist["nonhook"] == 10894
    assert h_dist["UNKNOWN"] == 131
    assert h_dist["hook"] + h_dist["nonhook"] + h_dist["UNKNOWN"] == 14458

def test_negative_net_preservation(loaded_data):
    """Ensure negative net transactions (gross < gas) are fully preserved and not clamped to zero."""
    fin = loaded_data["summary"]["global_financials"]
    assert fin["net_negative_count"] == 1076
    assert fin["net_negative_usd_sum"] < 0
    assert round(fin["net_negative_usd_sum"], 2) == -15.32

def test_receipt_join_and_coverage(loaded_data):
    """
    Ensure receipt join joins exactly 50 basis transactions,
    with exactly 1 in the 4+ category, leaving 1504 unjoined (inherited estimate only).
    """
    rc = loaded_data["summary"]["receipt_coverage"]
    assert rc["total_receipts_indexed"] == 79
    assert rc["basis_tx_joined"] == 50
    assert rc["legs_4plus_joined"] == 1
    assert rc["legs_4plus_unjoined"] == 1504

def test_four_plus_decision_threshold(loaded_data):
    """
    Decision metric test:
    4+ net profit is $134.94, representing 5.51% of all known net profit (> 5% threshold).
    Top 5 removed net profit is $111.19 (> 0 non-zero scale).
    Qualifies for low cost standby and 4-hop replay expansion spec.
    """
    m4 = loaded_data["summary"]["four_plus_decision_metrics"]
    assert m4["tx_count"] == 1505
    assert round(m4["net_usd_sum"], 2) == 134.94
    assert round(m4["net_share"] * 100, 2) == 5.51
    assert m4["threshold_5pct_exceeded"] is True
    assert round(m4["net_top5_removed_usd"], 2) == 111.19
    assert m4["remains_non_zero_after_top5"] is True
    assert m4["g015_recommendation"] == "LOW_COST_STANDBY"

def test_real_sample_cases_recalculation(loaded_data):
    """Verify detailed recalculation for sampled cases."""
    cases = loaded_data["cases"]
    c1 = cases["case_1_joined_4hop"]
    assert c1["tx_hash"] == "0x6726d890155fd81c919dd4ba2b3fbb076ad5ff94841707c194611a1e695af534"
    assert c1["swap_count"] == 4
    assert c1["receipt_from"].lower() == c1["basis_invoker_from"].lower()
    assert c1["receipt_to"].lower() == c1["basis_invoker_to"].lower()
    assert c1["receipt_gas_used"] == 700879
    assert round(c1["confirmed_gross_usd"] - c1["gas_usd"], 6) == round(c1["net_usd"], 6)

    c3 = cases["case_3_unjoined_negative_4hop"]
    assert c3["net_usd"] < 0
    assert c3["gas_usd"] > c3["confirmed_gross_usd"]
