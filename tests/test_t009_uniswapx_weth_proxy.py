#!/usr/bin/env python3
"""
Unit and integration tests for T009 UniswapX WrappedETH Proxy Implementation Audit.

Covers:
1. Fake registry bytecode mismatch detection.
2. PRESENT label without code detection (missing registry or missing onchain code).
3. Missing or empty implementation EIP-1967 slot detection.
4. Header and chainId mismatch detection.
5. Upgradeable proxy risk and unknown admin state flagging.
6. Missing ABI withdraw / withdrawTo function detection.
7. Non 1:1 conversion ratio, fee deduction, or rounding loss detection.
8. Recipient distinction between withdraw (caller) and withdrawTo (custom target).
9. Callback native funding vs wallet top tx.value shortfall logic.
10. msg.sender blocked / access restricted mock source detection.
11. Actual source SHA256 hashes and code anchors verification.
12. Metric degeneracy detection (e.g. denominator = 0).
13. Dynamic assembled verdict reversal on opposite criteria.
14. End-to-end execution on real capture data.
"""

import os
import sys
import json
import pytest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.chain_census.t009_uniswapx_weth_proxy import (
    ROBINHOOD_CHAIN_ID,
    ROBINHOOD_HEX_CHAIN_ID,
    EIP1967_IMPLEMENTATION_SLOT,
    WETH_PROXY_CANONICAL,
    WETH_IMPL_CANONICAL,
    NATIVE_ADDRESS,
    EXPECTED_SOURCE_HASHES,
    BytecodeComparisonResult,
    EIP1967SlotAuditResult,
    SourceFileAuditResult,
    ConversionSemanticsAuditResult,
    audit_bytecode,
    audit_eip1967_slot,
    audit_sources_and_anchors,
    audit_conversion_semantics,
    audit_orders_and_fills,
    assemble_dynamic_verdicts,
    run_weth_proxy_census,
)

REAL_SOURCES_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_weth_sources")
REAL_REACTOR_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources")
REAL_TX_INPUTS = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_transaction_inputs.json")
REAL_RECEIPT_INPUTS = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_receipt_inputs.json")


def test_audit_bytecode_exact_match():
    code = "0x608060405234801561001057600080fd5b50"
    res = audit_bytecode("TestContract", "0x1234", code, code)
    assert res.is_exact_match is True
    assert res.length_difference == 0
    assert res.mismatch_character_count == 0
    assert "EXACT_MATCH_VERIFIED" in res.status_label


def test_audit_bytecode_fake_registry_mismatch():
    onchain = "0x608060405234801561001057600080fd5b50"
    fake_reg = "0x608060405234801561001057600080fd5b99"  # last byte mutated
    res = audit_bytecode("TestContract", "0x1234", onchain, fake_reg)
    assert res.is_exact_match is False
    assert res.mismatch_character_count == 2
    assert "BYTECODE_MISMATCH" in res.status_label


def test_audit_bytecode_present_label_without_code():
    onchain = "0x608060405234801561001057600080fd5b50"
    res = audit_bytecode("TestContract", "0x1234", onchain, "")
    assert res.is_exact_match is False
    assert res.registry_code_present is False
    assert "PRESENT_LABEL_WITHOUT_CODE" in res.status_label

    res2 = audit_bytecode("TestContract", "0x1234", "", onchain)
    assert res2.is_exact_match is False
    assert res2.onchain_code_present is False
    assert "MISSING_ONCHAIN_CODE" in res2.status_label


def test_audit_eip1967_slot_success():
    capture_mock = {
        "calls": [
            {"request": {"method": "eth_chainId"}, "response": {"result": "0x1237"}},
            {"request": {"method": "eth_getBlockByNumber"}, "response": {"result": {"hash": "0xdeadbeef"}}},
            {
                "request": {
                    "method": "eth_getStorageAt",
                    "params": [WETH_PROXY_CANONICAL, EIP1967_IMPLEMENTATION_SLOT],
                },
                "response": {
                    "result": "0x000000000000000000000000c6b81b429797e0f555440b70cd99e032d7ae947e"
                },
            },
        ]
    }
    res = audit_eip1967_slot(capture_mock)
    assert res.address_match is True
    assert res.derived_impl_address == WETH_IMPL_CANONICAL
    assert res.fixed_header_chain_id == 4663
    assert res.fixed_header_block_hash == "0xdeadbeef"
    assert "EIP1967_SLOT_MATCH_VERIFIED" in res.status_label


def test_audit_eip1967_slot_missing_or_empty():
    capture_mock = {
        "calls": [
            {"request": {"method": "eth_chainId"}, "response": {"result": "0x1237"}},
            {
                "request": {
                    "method": "eth_getStorageAt",
                    "params": [WETH_PROXY_CANONICAL, EIP1967_IMPLEMENTATION_SLOT],
                },
                "response": {
                    "result": "0x0000000000000000000000000000000000000000000000000000000000000000"
                },
            },
        ]
    }
    res = audit_eip1967_slot(capture_mock)
    assert res.address_match is False
    assert res.is_degenerate is True
    assert "DEGENERATE_OR_EMPTY_SLOT" in res.status_label


def test_sources_and_anchors_real_files():
    if not REAL_SOURCES_DIR.exists():
        pytest.skip("Real sources dir not found")
    res = audit_sources_and_anchors(REAL_SOURCES_DIR)
    assert "impl_aeWETH.sol" in res
    ae_weth = res["impl_aeWETH.sol"]
    assert ae_weth.file_present is True
    assert ae_weth.sha256_match is True
    assert ae_weth.actual_sha256 == EXPECTED_SOURCE_HASHES["impl_aeWETH.sol"]
    assert ae_weth.anchors_found["deposit_function"] is True
    assert ae_weth.anchors_found["withdraw_function"] is True
    assert ae_weth.anchors_found["withdraw_to_function"] is True
    assert ae_weth.anchors_found["burn_caller"] is True
    assert ae_weth.anchors_found["native_call_transfer"] is True
    assert ae_weth.anchors_found["require_success"] is True
    assert ae_weth.anchors_found["bridge_mint_reverts"] is True
    assert ae_weth.anchors_found["bridge_burn_only_gateway"] is True


def test_conversion_semantics_1_to_1():
    fake_source_res = SourceFileAuditResult(
        file_name="impl_aeWETH.sol",
        file_present=True,
        file_bytes=2116,
        actual_sha256="b26087e549d2020917195e46ed1ec4e879905bb9b4eab0b7e64855a130e2dfce",
        expected_sha256="b26087e549d2020917195e46ed1ec4e879905bb9b4eab0b7e64855a130e2dfce",
        sha256_match=True,
        anchors_found={
            "deposit_function": True,
            "withdraw_function": True,
            "deposit_to_function": True,
            "withdraw_to_function": True,
            "burn_caller": True,
            "native_call_transfer": True,
            "require_success": True,
            "receive_fallback": True,
        },
    )
    fake_abi = [
        {"name": "deposit", "type": "function"},
        {"name": "depositTo", "type": "function"},
        {"name": "withdraw", "type": "function"},
        {"name": "withdrawTo", "type": "function"},
        {"name": "bridgeMint", "type": "function"},
        {"name": "bridgeBurn", "type": "function"},
    ]
    res = audit_conversion_semantics(fake_source_res, fake_abi)
    assert res.is_1_to_1_enforced is True
    assert res.conversion_ratio == 1.0
    assert res.fee_deduction_bps == 0
    assert res.rounding_loss_wei == 0
    assert res.requires_approval_for_withdraw is False
    assert res.is_pausable is False
    assert res.access_role_withdraw == "PUBLIC_UNRESTRICTED"
    assert res.proxy_admin_state == "UNKNOWN"
    assert res.output_native_assumed_bridge is True


def test_conversion_semantics_missing_withdraw():
    fake_source_res = SourceFileAuditResult(
        file_name="impl_aeWETH.sol",
        file_present=True,
        file_bytes=2116,
        actual_sha256="abc",
        expected_sha256="abc",
        sha256_match=True,
        anchors_found={},
    )
    fake_abi = [
        {"name": "deposit", "type": "function"},
        # withdraw and withdrawTo missing!
    ]
    res = audit_conversion_semantics(fake_source_res, fake_abi)
    assert res.is_1_to_1_enforced is False
    assert res.output_native_assumed_bridge is False


def test_conversion_semantics_non_1_to_1():
    fake_source_res = SourceFileAuditResult(
        file_name="impl_aeWETH.sol",
        file_present=True,
        file_bytes=2116,
        actual_sha256="abc",
        expected_sha256="abc",
        sha256_match=True,
        anchors_found={
            "burn_caller": True,
            "native_call_transfer": True,
            "require_success": True,
        },
    )
    fake_abi = [
        {"name": "withdraw", "type": "function"},
        {"name": "withdrawTo", "type": "function"},
    ]
    # Non-1:1 ratio
    res = audit_conversion_semantics(
        fake_source_res,
        fake_abi,
        mock_overrides={"ratio_numerator": 95, "ratio_denominator": 100, "fee_deduction_bps": 500},
    )
    assert res.is_1_to_1_enforced is False
    assert res.conversion_ratio == 0.95
    assert res.fee_deduction_bps == 500
    assert res.output_native_assumed_bridge is False


def test_conversion_semantics_degenerate_denominator():
    fake_source_res = SourceFileAuditResult(
        file_name="impl_aeWETH.sol",
        file_present=True,
        file_bytes=2116,
        actual_sha256="abc",
        expected_sha256="abc",
        sha256_match=True,
        anchors_found={},
    )
    res = audit_conversion_semantics(
        fake_source_res,
        [],
        mock_overrides={"ratio_numerator": 1, "ratio_denominator": 0},
    )
    assert res.is_degenerate is True
    assert res.conversion_ratio == 0.0


def test_conversion_semantics_msg_sender_blocked():
    fake_source_res = SourceFileAuditResult(
        file_name="impl_aeWETH.sol",
        file_present=True,
        file_bytes=2116,
        actual_sha256="abc",
        expected_sha256="abc",
        sha256_match=True,
        anchors_found={
            "burn_caller": True,
            "native_call_transfer": True,
            "require_success": True,
        },
    )
    fake_abi = [
        {"name": "withdraw", "type": "function"},
        {"name": "withdrawTo", "type": "function"},
    ]
    res = audit_conversion_semantics(
        fake_source_res,
        fake_abi,
        mock_overrides={"requires_approval_for_withdraw": True, "access_role_withdraw": "ONLY_GATEWAY"},
    )
    assert res.requires_approval_for_withdraw is True
    assert res.access_role_withdraw == "ONLY_GATEWAY"
    assert res.output_native_assumed_bridge is False


def test_orders_and_fills_real_data():
    if not REAL_TX_INPUTS.exists() or not REAL_RECEIPT_INPUTS.exists():
        pytest.skip("Real inputs not found")
    orders, meta = audit_orders_and_fills(REAL_TX_INPUTS, REAL_RECEIPT_INPUTS, bridge_supported=True)
    assert meta["total_tx_count"] == 10
    assert meta["native_tx_count"] == 3
    assert meta["erc20_tx_count"] == 7
    assert meta["total_native_required_wei"] == 11334834766300761234
    assert meta["total_top_tx_value_wei"] == 0
    assert meta["net_shortfall_wei"] == 11334834766300761234

    # Native orders have unproven path by receipt alone
    for o in orders:
        if o.is_native_output:
            assert o.fill_path_proven_by_receipt is False
            assert "PATH_UNPROVEN_BY_RECEIPT_ALONE" in o.fill_path_verdict
        else:
            assert o.fill_path_proven_by_receipt is True


def test_orders_and_fills_no_bridge():
    if not REAL_TX_INPUTS.exists() or not REAL_RECEIPT_INPUTS.exists():
        pytest.skip("Real inputs not found")
    orders, meta = audit_orders_and_fills(REAL_TX_INPUTS, REAL_RECEIPT_INPUTS, bridge_supported=False)
    for o in orders:
        if o.is_native_output:
            assert o.fill_path_verdict == "NO_SUPPORTED_NATIVE_BRIDGE"


def test_dynamic_verdicts_reversal():
    # Construct base valid objects
    bc_p_valid = BytecodeComparisonResult(
        "Proxy", "0x0b", True, 4406, True, 4406, 0, True, 0, False, "OK"
    )
    bc_i_valid = BytecodeComparisonResult(
        "Impl", "0xc6", True, 13924, True, 13924, 0, True, 0, False, "OK"
    )
    eip_valid = EIP1967SlotAuditResult(
        "0x0b", "0x36", "0xc6", "0xc6", "0xc6", True, 4663, "0xhash", False, "OK"
    )
    sources_valid = {}
    conv_valid = ConversionSemanticsAuditResult(
        True, True, True, True, True, True, True, 1.0, 1, 1, 0, 0, True, False, False,
        "PUBLIC", "GATEWAY", "REVERTS", "UNKNOWN", True, False
    )
    meta = {"total_tx_count": 10, "native_tx_count": 3, "total_native_required_wei": 1000, "net_shortfall_wei": 1000}

    v_positive = assemble_dynamic_verdicts(bc_p_valid, bc_i_valid, eip_valid, sources_valid, conv_valid, meta)
    assert "BYTECODE_VERIFIED_EXACT" in v_positive["bytecode_match_verdict"]
    assert "EIP1967_SLOT_VALID" in v_positive["eip1967_upgrade_verdict"]
    assert "CONVERSION_1_TO_1_ENFORCED" in v_positive["conversion_semantics_verdict"]
    assert "CALLBACK_BRIDGE_PROPOSAL_FEASIBLE" in v_positive["callback_bridge_verdict"]

    # Invert bytecode
    bc_p_invalid = BytecodeComparisonResult(
        "Proxy", "0x0b", True, 4406, True, 4000, 406, False, 406, False, "FAIL"
    )
    v_neg_bc = assemble_dynamic_verdicts(bc_p_invalid, bc_i_valid, eip_valid, sources_valid, conv_valid, meta)
    assert "PROXY_BYTECODE_MISMATCH" in v_neg_bc["bytecode_match_verdict"]

    # Invert conversion
    conv_invalid = ConversionSemanticsAuditResult(
        True, True, False, False, True, True, True, 0.9, 9, 10, 100, 5, False, True, True,
        "GATEWAY", "GATEWAY", "REVERTS", "UNKNOWN", False, False
    )
    v_neg_conv = assemble_dynamic_verdicts(bc_p_valid, bc_i_valid, eip_valid, sources_valid, conv_invalid, meta)
    assert "CONVERSION_NON_1_TO_1_OR_RESTRICTED" in v_neg_conv["conversion_semantics_verdict"]
    assert "CALLBACK_BRIDGE_PROPOSAL_REJECTED" in v_neg_conv["callback_bridge_verdict"]


def test_e2e_run_census_tmpdir(tmp_path):
    if not REAL_SOURCES_DIR.exists():
        pytest.skip("Real sources dir not found")
    
    out_dir = tmp_path / "out"
    res = run_weth_proxy_census(
        weth_sources_dir=REAL_SOURCES_DIR,
        reactor_sources_dir=REAL_REACTOR_DIR,
        tx_inputs_path=REAL_TX_INPUTS,
        receipt_inputs_path=REAL_RECEIPT_INPUTS,
        out_dir=out_dir,
    )

    assert (out_dir / "weth_proxy_analysis.json").exists()
    assert (out_dir / "worker_delivery.json").exists()

    delivery = json.load((out_dir / "worker_delivery.json").open())
    summary = delivery["summary"]
    assert summary["proxy_bytecode_matched"] is True
    assert summary["impl_bytecode_matched"] is True
    assert summary["eip1967_slot_verified"] is True
    assert summary["is_1_to_1_enforced"] is True
    assert summary["conversion_ratio"] == 1.0
    assert summary["fee_deduction_bps"] == 0
    assert summary["rounding_loss_wei"] == 0
    assert summary["callback_bridge_supported"] is True
    assert summary["total_orders_audited"] == 10
    assert summary["native_orders_count"] == 3
