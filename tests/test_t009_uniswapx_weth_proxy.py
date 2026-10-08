#!/usr/bin/env python3
"""
Unit and integration tests for T009 UniswapX WrappedETH Proxy Implementation Audit.

Covers:
1. Fake registry bytecode mismatch detection.
2. PRESENT label without code detection (missing registry or missing onchain code).
3. EIP-1967 full verification: proxy, slot, chain, RPC ID, EIP-1898 blockHash, status, upper 12-byte zero padding, derived impl.
4. EIP-1967 zero-padding failure, RPC ID mismatch, and parameter error detection.
5. Upgradeable proxy risk and unknown admin state flagging.
6. Source SHA256 integrity requirement: source_sha256_match=false MUST NOT authenticate conversion.
7. Missing ABI withdraw / withdrawTo function detection.
8. Non 1:1 conversion ratio, fee deduction, or rounding loss detection.
9. Recipient distinction between direct funding via withdrawTo(reactor, amount) and two-step withdraw(amount)->send.
10. Callback native funding vs wallet top tx.value shortfall logic.
11. msg.sender blocked / access restricted mock source detection.
12. Actual source SHA256 hashes and code anchors verification.
13. Metric degeneracy detection (e.g. denominator = 0).
14. Real data join by Fill order_hash against independent receipt required check records.
15. Shuffled, reduced, and mutated input test cases verifying dynamic reversal without index/prefilled values.
16. Duplicate, missing, and identity conflict detection during orders join.
17. Exclusivity override (25 bps) verified as non-exclusive filler user output price improvement during exclusive window.
18. Source attestation against verified registry metadata (not complete runtime compile).
19. Dynamic assembled verdict reversal on opposite criteria.
20. End-to-end execution on real capture data.
"""

import os
import sys
import copy
import json
import tempfile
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
    REACTOR_ADDRESS_CANONICAL,
    FILL_EVENT_TOPIC,
    EXPECTED_SOURCE_HASHES,
    DEFAULT_RECEIPT_REQUIRED_PATH,
    BytecodeComparisonResult,
    EIP1967SlotAuditResult,
    SourceFileAuditResult,
    ConversionSemanticsAuditResult,
    NativeOrderAuditRecord,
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
REAL_RECEIPT_REQUIRED = DEFAULT_RECEIPT_REQUIRED_PATH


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


def test_audit_eip1967_slot_full_verification_success():
    capture_mock = {
        "calls": [
            {"request": {"method": "eth_chainId", "id": 1}, "response": {"result": "0x1237", "id": 1}},
            {"request": {"method": "eth_getBlockByNumber", "id": 2}, "response": {"result": {"hash": "0x4100496e"}, "id": 2}},
            {
                "request": {
                    "method": "eth_getStorageAt",
                    "id": 3,
                    "params": [
                        WETH_PROXY_CANONICAL,
                        EIP1967_IMPLEMENTATION_SLOT,
                        {"blockHash": "0x4100496e", "requireCanonical": True},
                    ],
                },
                "response": {
                    "id": 3,
                    "result": "0x000000000000000000000000c6b81b429797e0f555440b70cd99e032d7ae947e",
                },
            },
        ]
    }
    res = audit_eip1967_slot(capture_mock)
    assert res.address_match is True
    assert res.proxy_match is True
    assert res.slot_match is True
    assert res.chain_id_match is True
    assert res.rpc_id_match is True
    assert res.eip1898_hash_match is True
    assert res.rpc_status_ok is True
    assert res.zero_pad_valid is True
    assert res.derived_impl_match is True
    assert res.derived_impl_address == WETH_IMPL_CANONICAL
    assert res.fixed_header_chain_id == 4663
    assert res.eip1898_queried_block_hash == "0x4100496e"
    assert "EIP1967_SLOT_FULL_VERIFIED" in res.status_label


def test_audit_eip1967_slot_zero_pad_invalid():
    # Non-zero upper 12 bytes (24 hex characters)
    capture_mock = {
        "calls": [
            {"request": {"method": "eth_chainId", "id": 1}, "response": {"result": "0x1237", "id": 1}},
            {"request": {"method": "eth_getBlockByNumber", "id": 2}, "response": {"result": {"hash": "0x4100496e"}, "id": 2}},
            {
                "request": {
                    "method": "eth_getStorageAt",
                    "id": 3,
                    "params": [
                        WETH_PROXY_CANONICAL,
                        EIP1967_IMPLEMENTATION_SLOT,
                        {"blockHash": "0x4100496e", "requireCanonical": True},
                    ],
                },
                "response": {
                    "id": 3,
                    "result": "0x000000000000000000000001c6b81b429797e0f555440b70cd99e032d7ae947e",  # corrupt pad
                },
            },
        ]
    }
    res = audit_eip1967_slot(capture_mock)
    assert res.zero_pad_valid is False
    assert res.address_match is False
    assert "ZERO_PAD_UPPER_12BYTES_INVALID" in res.status_label


def test_audit_eip1967_slot_rpc_id_mismatch():
    capture_mock = {
        "calls": [
            {"request": {"method": "eth_chainId", "id": 1}, "response": {"result": "0x1237", "id": 1}},
            {"request": {"method": "eth_getBlockByNumber", "id": 2}, "response": {"result": {"hash": "0x4100496e"}, "id": 2}},
            {
                "request": {
                    "method": "eth_getStorageAt",
                    "id": 3,
                    "params": [
                        WETH_PROXY_CANONICAL,
                        EIP1967_IMPLEMENTATION_SLOT,
                        {"blockHash": "0x4100496e", "requireCanonical": True},
                    ],
                },
                "response": {
                    "id": 999,  # mismatched id!
                    "result": "0x000000000000000000000000c6b81b429797e0f555440b70cd99e032d7ae947e",
                },
            },
        ]
    }
    res = audit_eip1967_slot(capture_mock)
    assert res.rpc_id_match is False
    assert res.address_match is False
    assert "RPC_ID_MISMATCH" in res.status_label


def test_audit_eip1967_slot_proxy_or_slot_mismatch():
    capture_mock = {
        "calls": [
            {"request": {"method": "eth_chainId", "id": 1}, "response": {"result": "0x1237", "id": 1}},
            {"request": {"method": "eth_getBlockByNumber", "id": 2}, "response": {"result": {"hash": "0x4100496e"}, "id": 2}},
            {
                "request": {
                    "method": "eth_getStorageAt",
                    "id": 3,
                    "params": [
                        "0x1111111111111111111111111111111111111111",  # wrong proxy
                        "0x2222222222222222222222222222222222222222222222222222222222222222",  # wrong slot
                        {"blockHash": "0x4100496e", "requireCanonical": True},
                    ],
                },
                "response": {
                    "id": 3,
                    "result": "0x000000000000000000000000c6b81b429797e0f555440b70cd99e032d7ae947e",
                },
            },
        ]
    }
    res = audit_eip1967_slot(capture_mock)
    assert res.proxy_match is False
    assert res.slot_match is False
    assert res.address_match is False
    assert "PROXY_PARAM_MISMATCH" in res.status_label
    assert "SLOT_PARAM_MISMATCH" in res.status_label


def test_audit_eip1967_slot_missing_or_empty():
    capture_mock = {
        "calls": [
            {"request": {"method": "eth_chainId", "id": 1}, "response": {"result": "0x1237", "id": 1}},
            {
                "request": {
                    "method": "eth_getStorageAt",
                    "id": 2,
                    "params": [WETH_PROXY_CANONICAL, EIP1967_IMPLEMENTATION_SLOT],
                },
                "response": {
                    "id": 2,
                    "result": "0x0000000000000000000000000000000000000000000000000000000000000000",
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


def test_conversion_semantics_source_sha256_mismatch():
    # Strict rule: source_sha256_match=false MUST NOT authenticate conversion
    fake_source_res = SourceFileAuditResult(
        file_name="impl_aeWETH.sol",
        file_present=True,
        file_bytes=2116,
        actual_sha256="badhash123",
        expected_sha256=EXPECTED_SOURCE_HASHES["impl_aeWETH.sol"],
        sha256_match=False,  # MISMATCH!
        anchors_found={
            "burn_caller": True,
            "native_call_transfer": True,
            "require_success": True,
        },
    )
    fake_abi = [
        {"name": "deposit", "type": "function"},
        {"name": "withdraw", "type": "function"},
        {"name": "withdrawTo", "type": "function"},
    ]
    res = audit_conversion_semantics(fake_source_res, fake_abi)
    assert res.source_sha256_match is False
    assert res.is_1_to_1_enforced is False
    assert res.output_native_assumed_bridge is False
    assert "SOURCE_HASH_UNVERIFIED" in res.status_label


def test_conversion_semantics_1_to_1():
    fake_source_res = SourceFileAuditResult(
        file_name="impl_aeWETH.sol",
        file_present=True,
        file_bytes=2116,
        actual_sha256=EXPECTED_SOURCE_HASHES["impl_aeWETH.sol"],
        expected_sha256=EXPECTED_SOURCE_HASHES["impl_aeWETH.sol"],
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
    assert "CONVERSION_1_TO_1_VERIFIED" in res.status_label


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


def test_orders_and_fills_real_data_joined():
    if not REAL_TX_INPUTS.exists() or not REAL_RECEIPT_INPUTS.exists() or not REAL_RECEIPT_REQUIRED.exists():
        pytest.skip("Real inputs not found")
    orders, meta = audit_orders_and_fills(
        tx_inputs_path=REAL_TX_INPUTS,
        receipt_inputs_path=REAL_RECEIPT_INPUTS,
        receipt_required_path=REAL_RECEIPT_REQUIRED,
        bridge_supported=True,
    )
    assert meta["total_tx_count"] == 10
    assert meta["native_tx_count"] == 3
    assert meta["erc20_tx_count"] == 7
    # Exactly 11334834766300761234 wei across transactions 0, 6, 7
    assert meta["total_native_required_wei"] == 11334834766300761234
    assert meta["total_top_tx_value_wei"] == 0
    assert meta["net_shortfall_wei"] == 11334834766300761234
    assert meta["has_consistency_error"] is False
    assert len(meta["identity_conflicts"]) == 0
    assert len(meta["duplicate_errors"]) == 0
    assert len(meta["missing_errors"]) == 0

    # Verify native orders are tx 0, 6, 7 (NOT hardcoded 0, 1, 8)
    native_indices = [o.tx_index for o in orders if o.is_native_output]
    assert native_indices == [0, 6, 7]

    # Verify non-native tokens are real tokens (USDC etc.), NOT WETH
    erc20_tokens = [o.output_token for o in orders if not o.is_native_output]
    assert "0x5fc5360d0400a0fd4f2af552add042d716f1d168" in erc20_tokens
    assert WETH_PROXY_CANONICAL not in erc20_tokens

    # Verify unproven path verdict
    for o in orders:
        if o.is_native_output:
            assert o.fill_path_proven_by_receipt is False
            assert "PATH_UNPROVEN_BY_RECEIPT_ALONE" in o.fill_path_verdict
        else:
            assert o.fill_path_proven_by_receipt is True


def test_orders_and_fills_shuffled_and_reduced():
    """
    Verifies that audit_orders_and_fills dynamically adapts when transactions
    are shuffled, reduced to 5 orders (e.g. 1 native + 4 erc20), without any index assumptions.
    """
    if not REAL_TX_INPUTS.exists() or not REAL_RECEIPT_INPUTS.exists() or not REAL_RECEIPT_REQUIRED.exists():
        pytest.skip("Real inputs not found")

    tx_data = json.load(REAL_TX_INPUTS.open())
    rc_data = json.load(REAL_RECEIPT_INPUTS.open())
    chk_data = json.load(REAL_RECEIPT_REQUIRED.open())

    # Pick 5 transactions: 1 native (index 6) and 4 erc20 (indices 1, 2, 3, 4) in reverse order
    subset_indices = [4, 3, 6, 2, 1]
    new_tx_records = [tx_data["records"][i] for i in subset_indices]
    new_rc_records = [rc_data["records"][i] for i in subset_indices]

    fd_tx, tx_file = tempfile.mkstemp(suffix="_tx.json")
    fd_rc, rc_file = tempfile.mkstemp(suffix="_rc.json")
    os.close(fd_tx)
    os.close(fd_rc)

    Path(tx_file).write_text(json.dumps({"records": new_tx_records}))
    Path(rc_file).write_text(json.dumps({"records": new_rc_records}))

    orders, meta = audit_orders_and_fills(
        tx_inputs_path=Path(tx_file),
        receipt_inputs_path=Path(rc_file),
        receipt_required_path=REAL_RECEIPT_REQUIRED,
        bridge_supported=True,
    )

    assert meta["total_tx_count"] == 5
    assert meta["native_tx_count"] == 1
    assert meta["erc20_tx_count"] == 4
    # The single native order was index 6 (2327223580346146771 wei)
    assert meta["total_native_required_wei"] == 2327223580346146771
    assert orders[2].is_native_output is True
    assert orders[2].required_native_amount_wei == 2327223580346146771


def test_orders_and_fills_mutated_amounts():
    """
    Verifies that mutating required native amounts in required JSON dynamically reflects
    in audit_orders_and_fills without hardcoding.
    """
    if not REAL_TX_INPUTS.exists() or not REAL_RECEIPT_INPUTS.exists() or not REAL_RECEIPT_REQUIRED.exists():
        pytest.skip("Real inputs not found")

    chk_data = json.load(REAL_RECEIPT_REQUIRED.open())
    # Double the required native amounts
    for row in chk_data["rows"]:
        for out in row.get("outputs", []):
            if out.get("token") == NATIVE_ADDRESS:
                orig = int(out.get("source_conditional_required", 0))
                out["source_conditional_required"] = str(orig * 2)

    fd_chk, chk_file = tempfile.mkstemp(suffix="_chk.json")
    os.close(fd_chk)
    Path(chk_file).write_text(json.dumps(chk_data))

    orders, meta = audit_orders_and_fills(
        tx_inputs_path=REAL_TX_INPUTS,
        receipt_inputs_path=REAL_RECEIPT_INPUTS,
        receipt_required_path=Path(chk_file),
        bridge_supported=True,
    )

    expected_doubled = 11334834766300761234 * 2
    assert meta["total_native_required_wei"] == expected_doubled
    assert meta["net_shortfall_wei"] == expected_doubled


def test_orders_and_fills_duplicate_and_identity_conflicts():
    if not REAL_TX_INPUTS.exists() or not REAL_RECEIPT_INPUTS.exists() or not REAL_RECEIPT_REQUIRED.exists():
        pytest.skip("Real inputs not found")

    chk_data = json.load(REAL_RECEIPT_REQUIRED.open())
    # Introduce identity mismatch: tamper tx_hash of row 0
    chk_data["rows"][0]["tx_hash"] = "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef"

    fd_chk, chk_file = tempfile.mkstemp(suffix="_chk.json")
    os.close(fd_chk)
    Path(chk_file).write_text(json.dumps(chk_data))

    orders, meta = audit_orders_and_fills(
        tx_inputs_path=REAL_TX_INPUTS,
        receipt_inputs_path=REAL_RECEIPT_INPUTS,
        receipt_required_path=Path(chk_file),
        bridge_supported=True,
    )

    assert meta["has_consistency_error"] is True
    assert len(meta["identity_conflicts"]) == 1
    assert "IDENTITY_CONFLICT" in meta["identity_conflicts"][0]


def test_callback_spec_routes_and_exclusivity_override():
    res = run_weth_proxy_census(
        weth_sources_dir=REAL_SOURCES_DIR,
        reactor_sources_dir=REAL_REACTOR_DIR,
        tx_inputs_path=REAL_TX_INPUTS,
        receipt_inputs_path=REAL_RECEIPT_INPUTS,
        receipt_required_path=REAL_RECEIPT_REQUIRED,
        out_dir=None,
    )
    spec = res["callback_specification"]
    step3 = spec["step_3_native_unwrap_and_funding"]
    assert "route_a_direct_funding" in step3
    assert "withdrawTo" in step3["route_a_direct_funding"]
    assert "route_b_twostep_funding" in step3
    assert "withdraw" in step3["route_b_twostep_funding"]

    excl = spec["constraints_retained"]["exclusive_override_pricing"]
    assert "25 bps" in excl
    assert "price improvement" in excl
    assert "not a protocol fee" in excl


def test_dynamic_verdicts_reversal():
    bc_p_valid = BytecodeComparisonResult(
        "Proxy", "0x0b", True, 4406, True, 4406, 0, True, 0, False, "OK"
    )
    bc_i_valid = BytecodeComparisonResult(
        "Impl", "0xc6", True, 13924, True, 13924, 0, True, 0, False, "OK"
    )
    eip_valid = EIP1967SlotAuditResult(
        "0x0b", "0x36", "0xc6", "0xc6", "0xc6", True, True, True, True, True, True, True, True, True, 4663, "0xhash", "0xhash", False, "OK"
    )
    sources_valid = {}
    conv_valid = ConversionSemanticsAuditResult(
        True, True, True, True, True, True, True, True, 1.0, 1, 1, 0, 0, True, False, False,
        "PUBLIC", "GATEWAY", "REVERTS", "UNKNOWN", True, False, "OK"
    )
    meta = {"total_tx_count": 10, "native_tx_count": 3, "total_native_required_wei": 1000, "net_shortfall_wei": 1000, "has_consistency_error": False}

    v_positive = assemble_dynamic_verdicts(bc_p_valid, bc_i_valid, eip_valid, sources_valid, conv_valid, meta)
    assert "BYTECODE_VERIFIED_EXACT" in v_positive["bytecode_match_verdict"]
    assert "EIP1967_SLOT_FULL_VERIFIED" in v_positive["eip1967_upgrade_verdict"]
    assert "CONVERSION_1_TO_1_ENFORCED" in v_positive["conversion_semantics_verdict"]
    assert "CALLBACK_BRIDGE_PROPOSAL_FEASIBLE" in v_positive["callback_bridge_verdict"]

    # Invert bytecode
    bc_p_invalid = BytecodeComparisonResult(
        "Proxy", "0x0b", True, 4406, True, 4000, 406, False, 406, False, "FAIL"
    )
    v_neg_bc = assemble_dynamic_verdicts(bc_p_invalid, bc_i_valid, eip_valid, sources_valid, conv_valid, meta)
    assert "PROXY_BYTECODE_MISMATCH" in v_neg_bc["bytecode_match_verdict"]

    # Invert conversion source sha256 match
    conv_unverified = ConversionSemanticsAuditResult(
        True, True, True, True, True, True, True, False, 1.0, 1, 1, 0, 0, False, False, False,
        "PUBLIC", "GATEWAY", "REVERTS", "UNKNOWN", False, False, "UNVERIFIED"
    )
    v_neg_source = assemble_dynamic_verdicts(bc_p_valid, bc_i_valid, eip_valid, sources_valid, conv_unverified, meta)
    assert "SOURCE_HASH_UNVERIFIED" in v_neg_source["conversion_semantics_verdict"]
    assert "CALLBACK_BRIDGE_PROPOSAL_REJECTED" in v_neg_source["callback_bridge_verdict"]


def test_e2e_run_census_tmpdir():
    if not REAL_SOURCES_DIR.exists():
        pytest.skip("Real sources dir not found")

    out_dir = Path(tempfile.mkdtemp(prefix="t009_census_out_"))
    res = run_weth_proxy_census(
        weth_sources_dir=REAL_SOURCES_DIR,
        reactor_sources_dir=REAL_REACTOR_DIR,
        tx_inputs_path=REAL_TX_INPUTS,
        receipt_inputs_path=REAL_RECEIPT_INPUTS,
        receipt_required_path=REAL_RECEIPT_REQUIRED,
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
    assert summary["erc20_orders_count"] == 7
    assert summary["total_native_required_wei"] == 11334834766300761234
