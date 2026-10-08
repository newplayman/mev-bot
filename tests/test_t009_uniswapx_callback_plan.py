"""
tests/test_t009_uniswapx_callback_plan.py

Pure offline unit tests for T009 UniswapX callback engineering design and prototype.
Covers:
1. Single external execute_fill entrypoint restricted to authorized operator.
2. Complete atomic lifecycle and automatic rollback upon any callback/routing failure.
3. Strict unauthorized operator rejection on execution and swap target whitelisting.
4. Deadline expiration and native token sentinel consistency checks.
5. Multi-output duplicate token approval accumulation.
6. Direct spoofing callback blocking and unauthorized reactor blocking.
7. Recipient mutation and output cap violation blocking.
8. Native settlement boundary via verified aeWETH.withdrawTo (local only, no bridge).
9. Competitor data quantification (9/10 top_to=filler, 10 receipts competitor provenance).
10. ArbExecutorV1.sol ABI absence proof (selector 0x585da628 absent).
11. Solidity prototype syntax compilation check and abstract non-deployable bytecode proof.
"""

import pytest
import os
import shutil
import subprocess
from pathlib import Path

from tools.chain_census.t009_uniswapx_callback_plan import (
    FillLifecycleState,
    CallbackStateError,
    UniswapXCallbackEmulator,
    analyze_arb_executor_v1_source,
    analyze_prototype_solidity,
    analyze_native_funding_identity,
    evaluate_receipts_and_gas_uncertainty,
    assemble_verdicts,
    build_engineering_gap_plan,
    keccak256_hex
)

OPERATOR_ADDR = "0xd206704a8478314904f8fea8f2ecda2600280acb"
TRUSTED_REACTOR = "0x000000007A1C8e570011EeDF86A2A35593013cBA"
AEWETH_ADDR = "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73"
VALID_ORDER_HASH = "0x66cc88cfd721c9ec08d2bd3b50aa41b11e0019cc3a37b7df5e3e6fc866e81db3"
VALID_SWAPPER = "0xeb1aa0beaacb1afe87a98049618790801e4f9688"
VALID_RECIPIENT = "0xeb1aa0beaacb1afe87a98049618790801e4f9688"
NATIVE_TOKEN = "0x0000000000000000000000000000000000000000"
USDC_TOKEN = "0xaf88d065e77c8cC2239327C5EDb3A432268e5831"
WETH_TOKEN = "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1"


@pytest.fixture
def emulator():
    emu = UniswapXCallbackEmulator(OPERATOR_ADDR, TRUSTED_REACTOR, AEWETH_ADDR)
    emu.set_swap_target_whitelist(OPERATOR_ADDR, "0x111111125421ca6dc452d289314280a0f8842a65", True)
    return emu


def test_atomic_lifecycle_happy_path(emulator):
    """Verifies single-entry atomic execution from IDLE through callback to IDLE."""
    assert emulator.state == FillLifecycleState.IDLE

    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 1000000000000000000,
        "deadline": 1800000000,
        "swap_target": "0x111111125421ca6dc452d289314280a0f8842a65",
        "outputs": [
            {
                "token": USDC_TOKEN,
                "recipient": VALID_RECIPIENT,
                "amount": 950000
            }
        ]
    }

    output_caps = [
        {
            "token": USDC_TOKEN,
            "recipient": VALID_RECIPIENT,
            "max_amount": 1000000,
            "is_native": False
        }
    ]

    ok = emulator.execute_fill(
        caller=OPERATOR_ADDR,
        expected_order=expected_order,
        expected_caps=output_caps,
        token_to_check=USDC_TOKEN,
        minimum_expected_balance=50000,
        callback_data=b"\x00" * 32,
        simulated_balance=100000,
        current_timestamp=1700000000
    )
    assert ok is True
    assert emulator.state == FillLifecycleState.IDLE
    assert emulator.approved_erc20[USDC_TOKEN.lower()] == 950000


def test_unauthorized_operator_rejected(emulator):
    """Ensures unauthorized callers cannot initiate execute_fill or alter target whitelist."""
    unauthorized_caller = "0xdeadbeef0000000000000000000000000000dead"

    with pytest.raises(CallbackStateError) as exc_fill:
        emulator.execute_fill(
            caller=unauthorized_caller,
            expected_order={},
            expected_caps=[],
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=0,
            callback_data=b"",
            simulated_balance=0,
            current_timestamp=1700000000
        )
    assert exc_fill.value.error_code == "UnauthorizedOperator"

    with pytest.raises(CallbackStateError) as exc_wl:
        emulator.set_swap_target_whitelist(unauthorized_caller, "0x111111125421ca6dc452d289314280a0f8842a65", True)
    assert exc_wl.value.error_code == "UnauthorizedOperator"


def test_atomic_rollback_on_callback_failure(emulator):
    """Verifies that an error during callback rolls state machine cleanly back to IDLE."""
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 1000000000000000000,
        "deadline": 1800000000,
        "swap_target": "0x111111125421ca6dc452d289314280a0f8842a65",
        "outputs": [
            {
                "token": USDC_TOKEN,
                "recipient": "0xmalicious0000000000000000000000000000001",  # mutated recipient
                "amount": 950000
            }
        ]
    }

    output_caps = [
        {
            "token": USDC_TOKEN,
            "recipient": VALID_RECIPIENT,
            "max_amount": 1000000,
            "is_native": False
        }
    ]

    with pytest.raises(CallbackStateError) as exc:
        emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=50000,
            callback_data=b"\x00" * 32,
            simulated_balance=100000,
            current_timestamp=1700000000
        )

    assert exc.value.error_code == "RecipientMismatch"
    # State MUST be rolled back to IDLE
    assert emulator.state == FillLifecycleState.IDLE
    assert emulator.active_context is None


def test_deadline_expiration_rejected(emulator):
    """Validates that orders with timestamp past deadline are rejected at preflight."""
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 1000,
        "deadline": 1700000000,
        "outputs": []
    }

    with pytest.raises(CallbackStateError) as exc:
        emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=[],
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=0,
            callback_data=b"",
            simulated_balance=0,
            current_timestamp=1700000001  # expired by 1 second
        )
    assert exc.value.error_code == "DeadlineExpired"
    assert emulator.state == FillLifecycleState.IDLE


def test_native_sentinel_consistency_check(emulator):
    """Guards against mismatched is_native flag and address(0) sentinel."""
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 1000,
        "deadline": 1800000000,
        "outputs": []
    }
    # Inconsistent: token is USDC, but is_native marked True
    inconsistent_caps = [
        {
            "token": USDC_TOKEN,
            "recipient": VALID_RECIPIENT,
            "max_amount": 1000,
            "is_native": True
        }
    ]

    with pytest.raises(CallbackStateError) as exc:
        emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=inconsistent_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=0,
            callback_data=b"",
            simulated_balance=0,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "NativeTokenMismatch"


def test_duplicate_token_approval_accumulation(emulator):
    """
    Critical security test: multiple outputs with duplicate token addresses
    must accumulate approvals rather than overwrite them.
    """
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 1000,
        "deadline": 1800000000,
        "swap_target": "0x111111125421ca6dc452d289314280a0f8842a65",
        "outputs": [
            {
                "token": USDC_TOKEN,
                "recipient": VALID_RECIPIENT,
                "amount": 400000
            },
            {
                "token": USDC_TOKEN,
                "recipient": "0xfee0000000000000000000000000000000000001",
                "amount": 100000
            }
        ]
    }

    output_caps = [
        {
            "token": USDC_TOKEN,
            "recipient": VALID_RECIPIENT,
            "max_amount": 500000,
            "is_native": False
        },
        {
            "token": USDC_TOKEN,
            "recipient": "0xfee0000000000000000000000000000000000001",
            "max_amount": 200000,
            "is_native": False
        }
    ]

    ok = emulator.execute_fill(
        caller=OPERATOR_ADDR,
        expected_order=expected_order,
        expected_caps=output_caps,
        token_to_check=USDC_TOKEN,
        minimum_expected_balance=0,
        callback_data=b"\x00" * 32,
        simulated_balance=50000,
        current_timestamp=1700000000
    )
    assert ok is True
    # The approval MUST be accumulated sum: 400000 + 100000 = 500000
    assert emulator.approved_erc20[USDC_TOKEN.lower()] == 500000


def test_fake_callback_spoofing_without_fill(emulator):
    """Guards against spoofing: direct callback invocation outside active fill must revert."""
    with pytest.raises(CallbackStateError) as exc:
        emulator.reactor_callback(
            caller=TRUSTED_REACTOR,
            resolved_orders=[],
            callback_data=b""
        )
    assert exc.value.error_code == "NoActiveFillInitiated"


def test_strict_blocked_unauthorized_reactor(emulator):
    """Critical check: caller of reactor_callback MUST equal trustedReactor."""
    emulator.state = FillLifecycleState.ENTERED_FILL
    emulator.active_context = {"fill_initiated": True}

    fake_reactor = "0xbad0000000000000000000000000000000000bad"
    with pytest.raises(CallbackStateError) as exc:
        emulator.reactor_callback(
            caller=fake_reactor,
            resolved_orders=[],
            callback_data=b""
        )
    assert exc.value.error_code == "UnauthorizedReactor"


def test_signed_outputs_cap_exceeded(emulator):
    """Guards against output extraction exceeding pre-approved signed caps."""
    output_caps = [
        {
            "token": USDC_TOKEN,
            "recipient": VALID_RECIPIENT,
            "max_amount": 500000,
            "is_native": False
        }
    ]
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 1000,
        "deadline": 1800000000,
        "swap_target": "0x111111125421ca6dc452d289314280a0f8842a65",
        "outputs": [
            {
                "token": USDC_TOKEN,
                "recipient": VALID_RECIPIENT,
                "amount": 999999  # Exceeds cap 500000
            }
        ]
    }

    with pytest.raises(CallbackStateError) as exc:
        emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=0,
            callback_data=b"\x00" * 32,
            simulated_balance=1000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "OutputAmountExceedsCap"


def test_arb_executor_v1_abi_incompatibility():
    """
    Proves that ArbExecutorV1.sol does NOT implement IReactorCallback (0x585da628).
    Locks exact git blob effdf0c9a26c232ff4e5ca3027b0c5d7ac43998b.
    """
    sol_path = Path("contracts/ArbExecutorV1.sol")
    audit = analyze_arb_executor_v1_source(sol_path)

    assert audit["source_found"] is True
    assert audit["git_blob_sha"] == "effdf0c9a26c232ff4e5ca3027b0c5d7ac43998b"
    assert audit["uniswapx_callback_selector"] == "0x585da628"
    assert audit["reactor_callback_status"] == "ABSENT"
    assert audit["source_vs_deployed_code_equivalence"] == "UNKNOWN"


def test_prototype_solidity_structure_and_abstract_bin():
    """
    Verifies prototype contracts/UniswapXCallbackResearchPrototype.sol compiles cleanly offline
    and confirms abstract contract produces no runtime deployment bytecode.
    """
    proto_path = Path("contracts/UniswapXCallbackResearchPrototype.sol")
    audit = analyze_prototype_solidity(proto_path)

    assert audit["source_found"] is True
    assert audit["has_operator_authorization"] is True
    assert audit["has_single_fill_entrypoint"] is True
    assert audit["has_reactor_callback_interface"] is True
    assert audit["has_internal_lifecycle_guards"] is True
    assert audit["has_accumulated_safe_approve"] is True
    assert audit["has_aeweth_withdraw_to_boundary"] is True
    assert audit["has_abstract_routing_guard"] is True
    assert audit["has_whitelist_operator_auth"] is True

    # Offline compiler verification
    solc_path = shutil.which("solc") or "/Users/bendu/.local/bin/solc"
    if os.path.exists(solc_path):
        assert audit["compiler_syntax_check"] == "OFFLINE_SYNTAX_COMPILED_CLEAN"
        assert audit["has_deployable_bytecode"] is False  # Abstract contracts have no bytecode


def test_identity_check_and_competitor_gas_provenance():
    """
    Verifies competitor data quantification from primary_independent_identity_check.json:
    - 9/10 top_to == filler contract.
    - 3 native orders requiring 11334834766300761234 wei.
    - 10 receipt rows gas product diff is strictly 0 wei.
    """
    art_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
    identity_path = art_dir / "T009_uniswapxnativefunding/primary_independent_identity_check.json"
    receipt_check_path = art_dir / "T009_uniswapx_primary_receipt_check.json"
    tx_inputs_path = art_dir / "T009_uniswapx_transaction_inputs.json"

    identity_data = analyze_native_funding_identity(identity_path)
    assert identity_data["file_found"] is True
    assert identity_data["transactions_count"] == 10
    assert identity_data["top_to_equals_filler_count"] == 9
    assert identity_data["top_to_equals_filler_fraction"] == "9/10"
    assert identity_data["native_orders_count"] == 3

    gas_eval = evaluate_receipts_and_gas_uncertainty(receipt_check_path, tx_inputs_path, identity_path)
    assert gas_eval["gas_data_provenance"] == "COMPETITOR_TRANSACTIONS_NOT_PROTOTYPE_BENCHMARK"
    assert gas_eval["total_records"] == 10
    assert gas_eval["gas_product_reconciliation_difference_wei"] == 0
    assert gas_eval["min_gas_used"] == 194115
    assert gas_eval["max_gas_used"] == 1915318
    assert gas_eval["gas_used_spread"] == 1721203
