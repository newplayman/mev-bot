"""Unit and integration tests for T008 asset-level evidence analyzer.

Verifies:
1. FlashLoan != LST (flashloan topics disambiguated from vault share conversion).
2. Name != identity (substrings like 'stETH', 'vault' rejected without verified ABI).
3. Missing share decimals => explicit '无法折算，原因是 X'.
4. Overlap & no double sum (associated net overlap computed with exact dollar excess).
5. Receipt invalid / mismatched hash handling (hash mismatch and execution failures flagged).
6. Full top50 inventory provenance (tested against actual census evidence files).
7. Dynamic verdict assembly (verdict flips with criteria data, no hardcoded conclusions).
8. Degeneracy handling (small n or near-zero denominator flagged DEGENERATE).
9. Static call plan safety (unverified tokens marked UNVERIFIED_DO_NOT_DISPATCH).

NOTE: Retains fixtures with mkdtemp under TMPDIR without cleanup per system rules.
"""

import json
import os
import tempfile
from typing import Dict, Any

import pytest

from tools.chain_census.t008_asset_evidence import (
    CandidateAssetRecord,
    PrioritizationSummary,
    ReceiptAuditRecord,
    assemble_dynamic_verdict,
    build_static_getter_call_plan,
    compute_file_sha256,
    evaluate_conversion_capability,
    execute_t008_census,
    get_disambiguation_proof_spec,
    inventory_top50_assets_and_flows,
    parse_receipt_log_flows,
    prioritize_top_candidates,
    FLASHLOAN_TOPICS,
    TRANSFER_TOPIC,
    ZERO_ADDRESS,
)

CENSUS_INPUT_ROOT = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census"


def test_flashloan_is_not_lst():
    """Verify FlashLoan events represent temporary liquidity loans, not LST conversions."""
    # Mock receipt with Balancer FlashLoan event topic
    balancer_topic = "0x0d7d75e01e9570fa3f555c52e3b122901a131bd0525b4d7166275804029deecd"
    mock_receipt = {
        "status": "0x1",
        "transactionHash": "0xaaa111",
        "blockNumber": "0x100",
        "logs": [
            {
                "address": "0xba12222222228d8ba445958a75a0704d566bf2c8",
                "topics": [balancer_topic],
                "data": "0x0",
            },
            {
                "address": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "topics": [
                    TRANSFER_TOPIC,
                    "0x000000000000000000000000ba12222222228d8ba445958a75a0704d566bf2c8",
                    "0x000000000000000000000000user000000000000000000000000000000000001",
                ],
                "data": "0x1000",
            },
        ],
    }

    audit = parse_receipt_log_flows("0xaaa111", mock_receipt)
    assert audit.is_success is True
    assert "BALANCER_FLASHLOAN" in audit.detected_flashloan_topics

    # Inventory with this receipt must NOT classify tokens as LST/vault candidates
    basis = [
        {
            "tx_hash": "0xaaa111",
            "net_usd": 50.0,
            "tokens": ["0x5fc5360d0400a0fd4f2af552add042d716f1d168"],
        }
    ]
    inv = inventory_top50_assets_and_flows(basis, {"0xaaa111": audit})
    assert inv["verified_vault_candidates_count"] == 0
    assert inv["txs_with_flashloan_events_count"] == 1
    item = inv["cycle_asset_inventory"][0]
    assert item["is_likely_vault_candidate"] is False
    assert item["verification_status"] == "UNVERIFIED_ASSET_IDENTITY"


def test_name_not_identity_and_substring_rejection():
    """Verify tokens cannot be assumed to be LST by name/symbol substring without verified ABI."""
    # A token address that might heuristically be called 'wstETH' or 'vaultToken'
    fake_token = "0x9999999999999999999999999999999999999999"
    basis = [
        {
            "tx_hash": "0xbbb222",
            "net_usd": 100.0,
            "tokens": [fake_token, ZERO_ADDRESS],
        }
    ]
    mock_audit = ReceiptAuditRecord(
        tx_hash="0xbbb222",
        block_number=1000,
        status="SUCCESS",
        is_success=True,
        log_count=0,
        all_emitters=[],
        transfer_flows=[],
        detected_flashloan_topics=[],
    )
    # Even if external metadata calls it 'wstETH', without verified source ABI proof, it is UNVERIFIED
    inv = inventory_top50_assets_and_flows(basis, {"0xbbb222": mock_audit})
    assert inv["verified_vault_candidates_count"] == 0
    for it in inv["cycle_asset_inventory"]:
        if it["token_address"] == fake_token:
            assert it["is_likely_vault_candidate"] is False
            assert it["verification_status"] == "UNVERIFIED_ASSET_IDENTITY"
            assert "LACKS_VERIFIED_ABI" in it["status_reason"]
        elif it["token_address"] == ZERO_ADDRESS:
            assert it["verification_status"] == "UNSUPPORTED_ETH_ZERO_ADDRESS"


def test_missing_share_decimals_conversion():
    """Verify rate conversion without decimals/price explicitly yields '无法折算，原因是 X'."""
    ok, reason = evaluate_conversion_capability(
        share_decimals=None,
        underlying_price_usd=2000.0,
        has_finite_executable_conversion=True,
    )
    assert ok is False
    assert reason == "无法折算，原因是缺少代币 decimals"

    ok, reason = evaluate_conversion_capability(
        share_decimals=18,
        underlying_price_usd=None,
        has_finite_executable_conversion=True,
    )
    assert ok is False
    assert reason == "无法折算，原因是缺少 underlying 资产可信价格预言机"

    ok, reason = evaluate_conversion_capability(
        share_decimals=18,
        underlying_price_usd=2000.0,
        has_finite_executable_conversion=False,
    )
    assert ok is False
    assert reason == "无法折算，原因是缺少有限可执行的折算函数与汇率证明"

    ok, reason = evaluate_conversion_capability(
        share_decimals=18,
        underlying_price_usd=2000.0,
        has_finite_executable_conversion=True,
    )
    assert ok is True
    assert reason == "折算前提完备"


def test_overlap_and_no_double_sum():
    """Verify overlap between candidates is accounted for with exact delta and no double counting."""
    # 2 transactions with overlapping tokens:
    # Tx1: net $100, tokens [A, B]
    # Tx2: net $50,  tokens [B, C]
    basis = [
        {"tx_hash": "0x1", "net_usd": 100.0, "tokens": ["0xa", "0xb"]},
        {"tx_hash": "0x2", "net_usd": 50.0, "tokens": ["0xb", "0xc"]},
        {"tx_hash": "0x3", "net_usd": 20.0, "tokens": ["0xd"]},
        {"tx_hash": "0x4", "net_usd": 10.0, "tokens": ["0xe"]},
        {"tx_hash": "0x5", "net_usd": 5.0, "tokens": ["0xf"]},
    ]
    # Naive sums:
    # token A: $100
    # token B: $150
    # token C: $50
    # token D: $20
    # token E: $10
    # token F: $5
    # Naive sum of all: $335
    # Union deduplicated net: 100 + 50 + 20 + 10 + 5 = $185
    # Double count excess: 335 - 185 = $150

    p = prioritize_top_candidates(basis, max_candidates=6)
    assert len(p.candidates) == 6
    assert p.candidates[0].token_address == "0xb"
    assert p.candidates[0].associated_net_usd == 150.0
    assert p.candidates[1].token_address == "0xa"
    assert p.candidates[1].associated_net_usd == 100.0

    assert abs(p.naive_sum_usd - 335.0) < 1e-4
    assert abs(p.union_deduplicated_net_usd - 185.0) < 1e-4
    assert abs(p.double_count_excess_usd - 150.0) < 1e-4
    assert p.is_degenerate is False


def test_receipt_invalid_and_mismatched_hash():
    """Verify receipts with failed status or mismatched transactionHash are identified."""
    # Mismatched hash
    rec_mismatch = {
        "tx_hash": "0xexpected_hash",
        "result": {
            "transactionHash": "0xdifferent_hash",
            "status": "0x1",
            "logs": [],
        },
    }
    audit1 = parse_receipt_log_flows("0xexpected_hash", rec_mismatch)
    assert audit1.is_mismatched_hash is True
    assert audit1.validation_error == "HASH_MISMATCH"

    # Failed tx
    rec_fail = {
        "tx_hash": "0xfailed_tx",
        "result": {
            "transactionHash": "0xfailed_tx",
            "status": "0x0",
            "logs": [],
        },
    }
    audit2 = parse_receipt_log_flows("0xfailed_tx", rec_fail)
    assert audit2.is_success is False
    assert audit2.validation_error == "TX_EXECUTION_FAILED"


def test_static_call_plan_unverified_flag():
    """Verify that unverified candidates are marked UNVERIFIED_DO_NOT_DISPATCH without RPC dispatch."""
    candidates = [
        CandidateAssetRecord(
            token_address=ZERO_ADDRESS,
            tx_count=10,
            associated_net_usd=100.0,
            tx_hashes=["0x1"],
            is_zero_address=True,
            has_verified_abi=False,
            is_likely_vault_candidate=False,
            verification_status="UNSUPPORTED_ETH_ZERO_ADDRESS",
            status_reason="NATIVE_ASSET",
        ),
        CandidateAssetRecord(
            token_address="0x1111111111111111111111111111111111111111",
            tx_count=5,
            associated_net_usd=80.0,
            tx_hashes=["0x2"],
            is_zero_address=False,
            has_verified_abi=False,
            is_likely_vault_candidate=False,
            verification_status="UNVERIFIED_ASSET_IDENTITY",
            status_reason="LACKS_VERIFIED_ABI",
        ),
        CandidateAssetRecord(
            token_address="0x2222222222222222222222222222222222222222",
            tx_count=5,
            associated_net_usd=80.0,
            tx_hashes=["0x3"],
            is_zero_address=False,
            has_verified_abi=True,
            is_likely_vault_candidate=True,
            verification_status="LIKELY_VAULT_CANDIDATE",
            status_reason="HAS_ABI",
        ),
    ]

    plan = build_static_getter_call_plan(candidates)
    assert len(plan) == 3
    assert plan[0]["dispatch_status"] == "UNVERIFIED_DO_NOT_DISPATCH"
    assert plan[1]["dispatch_status"] == "UNVERIFIED_DO_NOT_DISPATCH"
    assert plan[2]["dispatch_status"] == "PLAN_READY_STATIC_ONLY_NO_LIVE_RPC"
    assert len(plan[2]["planned_calls"]) > 0


def test_dynamic_verdict_flipping():
    """Verify dynamic verdict assembly sentence flips between positive and negative criteria."""
    # Negative case (0 verified vaults)
    verdict_neg = assemble_dynamic_verdict(
        total_tx_count=50,
        distinct_tokens_count=38,
        top10_naive_sum=2082.5059,
        top10_union_net=901.8165,
        excess_usd=1180.6894,
        verified_vault_count=0,
        unverified_tokens_count=38,
        flashloan_tx_count=0,
        is_degenerate=False,
    )
    assert verdict_neg["verdict_code"] == "UNKNOWN_LST_CONVERSION_UNPROVEN"
    assert verdict_neg["is_negative_finding"] is False
    assert "路线未证伪" in verdict_neg["verdict_summary"]
    assert "2082.5059" in verdict_neg["overlap_summary"]
    assert "1180.6894" in verdict_neg["overlap_summary"]

    # Positive case (simulated 2 verified vaults)
    verdict_pos = assemble_dynamic_verdict(
        total_tx_count=50,
        distinct_tokens_count=38,
        top10_naive_sum=2082.5059,
        top10_union_net=901.8165,
        excess_usd=1180.6894,
        verified_vault_count=2,
        unverified_tokens_count=36,
        flashloan_tx_count=0,
        is_degenerate=False,
    )
    assert verdict_pos["verdict_code"] == "POSITIVE_VAULT_EVIDENCE_CONFIRMED"
    assert verdict_pos["is_negative_finding"] is False
    assert "证实存在 LST/Vault" in verdict_pos["verdict_summary"]


def test_degeneracy_detection():
    """Verify small sample size or zero denominator triggers DEGENERATE flag."""
    verdict_degen = assemble_dynamic_verdict(
        total_tx_count=2,
        distinct_tokens_count=1,
        top10_naive_sum=0.0,
        top10_union_net=0.0,
        excess_usd=0.0,
        verified_vault_count=0,
        unverified_tokens_count=1,
        flashloan_tx_count=0,
        is_degenerate=True,
        degeneracy_reason="DEGENERATE_SAMPLE_TOO_SMALL_N_2",
    )
    assert verdict_degen["verdict_code"] == "DEGENERATE"
    assert verdict_degen["is_degenerate"] is True
    assert "判据退化" in verdict_degen["verdict_summary"]


def test_full_top50_inventory_provenance():
    """Integration test against actual census evidence files to prove provenance and metrics."""
    basis_path = os.path.join(CENSUS_INPUT_ROOT, "T005_basis.jsonl")
    receipts_path = os.path.join(CENSUS_INPUT_ROOT, "T006_top50_receipts_complete.jsonl")
    manifest_path = os.path.join(CENSUS_INPUT_ROOT, "T006_sample_manifest.json")
    v_manifest_path = os.path.join(CENSUS_INPUT_ROOT, "T006_verified_sources/manifest.json")

    if not (os.path.exists(basis_path) and os.path.exists(receipts_path)):
        pytest.skip("Census input files not present in runtime environment")

    res = execute_t008_census(
        basis_path=basis_path,
        receipts_path=receipts_path,
        manifest_path=manifest_path,
        verified_sources_manifest_path=v_manifest_path,
    )

    prov = res["provenance"]
    assert prov["basis_sha256"] == "2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1"
    assert prov["receipts_sha256"] == "27f5750f09adf95056b2e0c7d92d6e08883e91a7e8f0c16bde18c5f808ab5419"

    inv = res["inventory"]
    assert inv["top50_tx_count"] == 50
    assert inv["distinct_cycle_tokens_count"] == 38
    assert inv["verified_vault_candidates_count"] == 0

    p = res["prioritization"]
    assert len(p["candidates"]) == 10
    # Check top candidate 0x5fc5360d0400a0fd4f2af552add042d716f1d168
    assert p["candidates"][0]["token_address"] == "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    assert p["candidates"][0]["tx_count"] == 49
    assert abs(p["union_deduplicated_net_usd"] - 901.8165) < 1e-3
    assert abs(p["double_count_excess_usd"] - 1180.6894) < 1e-3

    # Verdict must be objective NEGATIVE
    v = res["verdict"]
    assert v["verdict_code"] == "UNKNOWN_LST_CONVERSION_UNPROVEN"
    assert v["is_negative_finding"] is False
    assert v["is_degenerate"] is False
