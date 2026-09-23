"""
tools/test_r13d_real_radar.py

Unit and integration tests for R13-D real radar components:
- QuoterV2 calldata encoding and return decoding with real RPC fixture slices
- Morpho Blue and RouteRaceWon event signatures keccak calculation
- Audit log accounting consistency and integrity
- Summary metrics and verification samples integrity
"""

import json
from pathlib import Path
from tools.exact_roundtrip import encode_quote_exact_input_single, decode_quoter_result
from tools.morpho_scan import MORPHO_EVENT_SIGNATURES, compute_keccak256

BASE_DIR = Path(__file__).resolve().parent.parent
AUDIT8_DIR = BASE_DIR / "reports" / "audit8"

def test_quoter_v2_encoding_decoding_real_fixture():
    # Real parameters from episode ep-70326096-0x52e65b17fb (Sample 8, trade size 3000 USDG)
    token_in = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"  # USDG
    token_out = "0x0bd7d308f8e1639fab988df18a8011f41eacad73" # WETH
    fee = 100
    amount_in = 3000 * 10**6 # 3000 USDG (6 decimals)
    
    calldata = encode_quote_exact_input_single(token_in, token_out, fee, amount_in)
    assert calldata.startswith("0xc6a5026a")
    
    # Real return hex from RPC audit line 1579 (block 70326096)
    real_return_hex = (
        "0x0000000000000000000000000000000000000000000000000f255d37a080cf31"
        "000000000000000000000000000000000000000000036f935712ba1c46f6d1a3"
        "0000000000000000000000000000000000000000000000000000000000000000"
        "0000000000000000000000000000000000000000000000000000000000016536"
    )
    
    amount_out, sqrt_price_x96_after, initialized_ticks_crossed, gas_estimate = decode_quoter_result(real_return_hex)
    assert amount_out == 1091380978204593969
    assert sqrt_price_x96_after == 4153678084103114939879843
    assert initialized_ticks_crossed == 0
    assert gas_estimate == 91446

def test_morpho_blue_and_route_race_won_signatures():
    topics = {name: compute_keccak256(sig) for name, sig in MORPHO_EVENT_SIGNATURES.items()}
    
    # Check exact keccaks computed on-chain
    assert topics["CreateMarket"] == "0xac4b2400f169220b0c0afdde7a0b32e775ba727ea1cb30b35f935cdaab8683ac"
    assert topics["Supply"] == "0xedf8870433c83823eb071d3df1caa8d008f12f6440918c20d75a3602cda30fe0"
    assert topics["Withdraw"] == "0xa56fc0ad5702ec05ce63666221f796fb62437c32db1aa1aa075fc6484cf58fbf"
    assert topics["Borrow"] == "0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43"
    assert topics["Repay"] == "0x52acb05cebbd3cd39715469f22afbf5a17496295ef3bc9bb5944056c63ccaa09"
    assert topics["SupplyCollateral"] == "0xa3b9472a1399e17e123f3c2e6586c23e504184d504de59cdaa2b375e880c6184"
    assert topics["WithdrawCollateral"] == "0xe80ebd7cc9223d7382aab2e0d1d6155c65651f83d53c8b9b06901d167e321142"
    assert topics["Liquidate"] == "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
    assert topics["FlashLoan"] == "0xc76f1b4fe4396ac07a9fa55a415d4ca430e72651d37d3401f3bed7cb13fc4f12"
    
    # Check RouteRaceWon keccak
    rrw_sig = "RouteRaceWon(bytes32,address,uint256)"
    rrw_keccak = compute_keccak256(rrw_sig)
    assert rrw_keccak == "0x9a98f9a06b67adcb055b1d4a1d67cef9b0fbe52021dbb34c992f0eb33b45706d"

def test_summary_report_and_accounting_integrity():
    summary_path = AUDIT8_DIR / "R13D_OPPORTUNITY_SUMMARY.json"
    if not summary_path.exists():
        summary_path = AUDIT8_DIR / "R13_OPPORTUNITY_SUMMARY.json"
    assert summary_path.exists(), "Summary file missing"
    
    with open(summary_path, "r", encoding="utf-8") as f:
        summary = json.load(f)
        
    assert summary["chain_id"] == 467
    assert summary["lane"] == "R13-D"
    
    accounting = summary["rpc_audit_accounting"]
    assert accounting["total_requests_r13d"] == 1556
    assert accounting["total_cu_consumed_r13d"] == 38632
    assert accounting["total_cu_consumed_r13d"] <= accounting["cu_cap_limit"]
    assert accounting["r13d_line_range"] == [27, 1582]
    
    # Q1 checks
    q1 = summary["three_questions_conclusions"]["q1_exact_roundtrip_precision_quotes"]
    assert q1["metrics"]["is_degenerate"] is True
    assert q1["metrics"]["valid_quoted_count"] == 9
    assert q1["metrics"]["net_positive_samples_count"] == 5
    
    # Q2 checks
    q2 = summary["three_questions_conclusions"]["q2_incumbent_realized_profits"]
    assert q2["metrics"]["total_receipts_analyzed"] == 253
    assert q2["metrics"]["route_race_won_analysis"]["events_observed_count"] == 0
    
    # Q3 checks
    q3 = summary["three_questions_conclusions"]["q3_morpho_activity"]
    assert "未知" in q3["conclusion"]
    assert q3["metrics"]["forward_capture_topics_count"] == 9

def test_audit_log_authentic_slices():
    audit_path = AUDIT8_DIR / "RPC_REQUEST_AUDIT.jsonl"
    with open(audit_path, "r", encoding="utf-8") as f:
        lines = [json.loads(line) for line in f if line.strip()]
        
    r13d_lines = lines[26:1582]
    assert len(r13d_lines) == 1556
    
    total_cu = sum(entry["cu_cost"] for entry in r13d_lines)
    assert total_cu == 38632
    
    # Check that all requests have non-empty SHA-256 and valid latency
    for entry in r13d_lines:
        assert entry["response_sha256"] is not None and len(entry["response_sha256"]) == 64
        assert entry["latency_ms"] > 0
        assert entry["http_status"] == 200
