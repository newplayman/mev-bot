"""
tests/test_t009_uniswapx_callback_plan.py

Pure unit tests for T009 UniswapX callback engineering design and prototype.
Covers state transitions, fake callbacks, fake orders, recipient mutation,
signed outputs caps, strict unauthorized reactor blocking, invalid router target blocking,
native premature refund prevention, and ArbExecutorV1 ABI incompatibility verification.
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
    evaluate_receipts_and_gas_uncertainty,
    assemble_verdicts,
    build_engineering_gap_plan,
    keccak256_hex
)

TRUSTED_REACTOR = "0x000000007A1C8e570011EeDF86A2A35593013cBA"
AEWETH_ADDR = "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73"
VALID_ORDER_HASH = "0x66cc88cfd721c9ec08d2bd3b50aa41b11e0019cc3a37b7df5e3e6fc866e81db3"
VALID_SWAPPER = "0xeb1aa0beaacb1afe87a98049618790801e4f9688"
VALID_RECIPIENT = "0xeb1aa0beaacb1afe87a98049618790801e4f9688"
NATIVE_TOKEN = "0x0000000000000000000000000000000000000000"
USDC_TOKEN = "0xaf88d065e77c8cC2239327C5EDb3A432268e5831"


@pytest.fixture
def emulator():
    emu = UniswapXCallbackEmulator(TRUSTED_REACTOR, AEWETH_ADDR)
    emu.add_whitelisted_target("0x111111125421ca6dc452d289314280a0f8842a65")
    return emu


def test_state_transition_happy_path(emulator):
    """Verifies complete legitimate lifecycle from IDLE to IDLE."""
    assert emulator.state == FillLifecycleState.IDLE

    output_caps = [
        {
            "token": USDC_TOKEN,
            "recipient": VALID_RECIPIENT,
            "max_amount": 1000000,
            "is_native": False
        }
    ]

    # Step 1: Preflight & Enter Fill
    emulator.preflight_and_enter_fill(
        reactor=TRUSTED_REACTOR,
        order_hash=VALID_ORDER_HASH,
        swapper=VALID_SWAPPER,
        deadline=1800000000,
        output_caps=output_caps
    )
    assert emulator.state == FillLifecycleState.ENTERED_FILL

    # Step 2: Reactor Callback
    resolved_orders = [
        {
            "hash": VALID_ORDER_HASH,
            "swapper": VALID_SWAPPER,
            "swap_target": "0x111111125421ca6dc452d289314280a0f8842a65",
            "outputs": [
                {
                    "token": USDC_TOKEN,
                    "recipient": VALID_RECIPIENT,
                    "amount": 950000
                }
            ]
        }
    ]
    emulator.reactor_callback(
        caller=TRUSTED_REACTOR,
        resolved_orders=resolved_orders,
        callback_data=b"\x00" * 32
    )
    assert emulator.state == FillLifecycleState.OUTPUTS_PREPARED
    assert emulator.approved_erc20[USDC_TOKEN.lower()] == 950000

    # Step 3: Finalize and Balance Check
    emulator.finalize_fill_and_refund(
        token_to_check=USDC_TOKEN,
        current_balance=100000,
        minimum_expected_balance=50000
    )
    assert emulator.state == FillLifecycleState.IDLE


def test_fake_callback_reverts_when_not_entered_fill(emulator):
    """Guards against spoofing: direct callback without initiated fill must be rejected."""
    assert emulator.state == FillLifecycleState.IDLE

    resolved_orders = [
        {
            "hash": VALID_ORDER_HASH,
            "swapper": VALID_SWAPPER,
            "outputs": []
        }
    ]
    with pytest.raises(CallbackStateError) as exc_info:
        emulator.reactor_callback(
            caller=TRUSTED_REACTOR,
            resolved_orders=resolved_orders,
            callback_data=b""
        )
    assert "NoActiveFillInitiated" in str(exc_info.value)


def test_fake_orders_hash_mismatch(emulator):
    """Order hash in callback must match the initiated order hash."""
    emulator.preflight_and_enter_fill(
        reactor=TRUSTED_REACTOR,
        order_hash=VALID_ORDER_HASH,
        swapper=VALID_SWAPPER,
        deadline=1800000000,
        output_caps=[]
    )

    fake_orders = [
        {
            "hash": "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
            "swapper": VALID_SWAPPER,
            "outputs": []
        }
    ]
    with pytest.raises(CallbackStateError) as exc_info:
        emulator.reactor_callback(
            caller=TRUSTED_REACTOR,
            resolved_orders=fake_orders,
            callback_data=b""
        )
    assert "OrderHashMismatch" in str(exc_info.value)


def test_recipient_mutation_blocked(emulator):
    """Attacker attempting to redirect output tokens to a different recipient must be blocked."""
    output_caps = [
        {
            "token": USDC_TOKEN,
            "recipient": VALID_RECIPIENT,
            "max_amount": 1000000,
            "is_native": False
        }
    ]
    emulator.preflight_and_enter_fill(
        reactor=TRUSTED_REACTOR,
        order_hash=VALID_ORDER_HASH,
        swapper=VALID_SWAPPER,
        deadline=1800000000,
        output_caps=output_caps
    )

    attacker_address = "0xdead00000000000000000000000000000000dead"
    mutated_orders = [
        {
            "hash": VALID_ORDER_HASH,
            "swapper": VALID_SWAPPER,
            "outputs": [
                {
                    "token": USDC_TOKEN,
                    "recipient": attacker_address,
                    "amount": 1000000
                }
            ]
        }
    ]
    with pytest.raises(CallbackStateError) as exc_info:
        emulator.reactor_callback(
            caller=TRUSTED_REACTOR,
            resolved_orders=mutated_orders,
            callback_data=b""
        )
    assert "RecipientMismatch" in str(exc_info.value)


def test_signed_outputs_cap_exceeded(emulator):
    """Output amounts exceeding the registered cap must revert."""
    output_caps = [
        {
            "token": USDC_TOKEN,
            "recipient": VALID_RECIPIENT,
            "max_amount": 500000,
            "is_native": False
        }
    ]
    emulator.preflight_and_enter_fill(
        reactor=TRUSTED_REACTOR,
        order_hash=VALID_ORDER_HASH,
        swapper=VALID_SWAPPER,
        deadline=1800000000,
        output_caps=output_caps
    )

    over_budget_orders = [
        {
            "hash": VALID_ORDER_HASH,
            "swapper": VALID_SWAPPER,
            "outputs": [
                {
                    "token": USDC_TOKEN,
                    "recipient": VALID_RECIPIENT,
                    "amount": 500001
                }
            ]
        }
    ]
    with pytest.raises(CallbackStateError) as exc_info:
        emulator.reactor_callback(
            caller=TRUSTED_REACTOR,
            resolved_orders=over_budget_orders,
            callback_data=b""
        )
    assert "OutputAmountExceedsCap" in str(exc_info.value)


def test_strict_blocked_unauthorized_reactor(emulator):
    """Calls from unauthenticated reactor callers must be strictly rejected."""
    fake_reactor = "0x9999999999999999999999999999999999999999"
    with pytest.raises(CallbackStateError) as exc_info:
        emulator.preflight_and_enter_fill(
            reactor=fake_reactor,
            order_hash=VALID_ORDER_HASH,
            swapper=VALID_SWAPPER,
            deadline=1800000000,
            output_caps=[]
        )
    assert "UnauthorizedReactor" in str(exc_info.value)


def test_invalid_router_target_blocked(emulator):
    """Unapproved AMM router targets must be rejected."""
    emulator.preflight_and_enter_fill(
        reactor=TRUSTED_REACTOR,
        order_hash=VALID_ORDER_HASH,
        swapper=VALID_SWAPPER,
        deadline=1800000000,
        output_caps=[]
    )

    unapproved_router = "0xbadbadbadbadbadbadbadbadbadbadbadbadbad0"
    orders = [
        {
            "hash": VALID_ORDER_HASH,
            "swapper": VALID_SWAPPER,
            "swap_target": unapproved_router,
            "outputs": []
        }
    ]
    with pytest.raises(CallbackStateError) as exc_info:
        emulator.reactor_callback(
            caller=TRUSTED_REACTOR,
            resolved_orders=orders,
            callback_data=b""
        )
    assert "TargetNotWhitelisted" in str(exc_info.value)


def test_native_cannot_refund_before_outputs(emulator):
    """Finalize / refund is strictly illegal if outputs have not yet been prepared."""
    emulator.preflight_and_enter_fill(
        reactor=TRUSTED_REACTOR,
        order_hash=VALID_ORDER_HASH,
        swapper=VALID_SWAPPER,
        deadline=1800000000,
        output_caps=[]
    )
    assert emulator.state == FillLifecycleState.ENTERED_FILL

    with pytest.raises(CallbackStateError) as exc_info:
        emulator.finalize_fill_and_refund(
            token_to_check=USDC_TOKEN,
            current_balance=1000,
            minimum_expected_balance=500
        )
    assert "NativeRefundPremature" in str(exc_info.value)


def test_arb_executor_v1_abi_incompatibility():
    """
    Validates ArbExecutorV1 source against UniswapX IReactorCallback selector.
    Proves that reactorCallback (0x585da628) is completely absent from all 15 selectors.
    """
    root_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxcallbackplan")
    sol_path = root_dir / "contracts/ArbExecutorV1.sol"
    audit = analyze_arb_executor_v1_source(sol_path)

    assert audit["source_found"] is True
    assert audit["git_blob_sha"] == "effdf0c9a26c232ff4e5ca3027b0c5d7ac43998b"
    assert audit["total_lines"] == 728
    assert audit["reactor_keyword_present"] is False
    assert audit["reactor_callback_status"] == "ABSENT"
    assert audit["uniswapx_callback_selector"] == "0x585da628"
    assert "0x585da628" not in audit["public_function_selectors"].values()
    assert audit["source_vs_deployed_code_equivalence"] == "UNKNOWN"


def test_prototype_solidity_structure_and_offline_solc():
    """
    Verifies contracts/UniswapXCallbackResearchPrototype.sol structure and
    local solc offline compilation syntax.
    """
    root_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxcallbackplan")
    proto_path = root_dir / "contracts/UniswapXCallbackResearchPrototype.sol"
    audit = analyze_prototype_solidity(proto_path)

    assert audit["source_found"] is True
    assert audit["has_reactor_callback_interface"] is True
    assert audit["has_aeweth_withdraw_to"] is True
    assert audit["has_abstract_routing_guard"] is True
    assert audit["has_state_machine_gate"] is True
    assert audit["mock_deployment_performed"] is False

    solc_path = shutil.which("solc") or "/Users/bendu/.local/bin/solc"
    if os.path.exists(solc_path):
        assert audit["offline_compiler_checked"] is True
        assert audit["compiler_syntax_check"] == "OFFLINE_SYNTAX_COMPILED_CLEAN"
    else:
        assert audit["compiler_syntax_check"] == "UNKNOWN_COMPILER_NOT_FOUND"


def test_receipts_and_gas_uncertainty_reconciliation():
    """
    Verifies that gas product calculation reconciles exactly (diff = 0 wei),
    quantifying gas uncertainty without adjectives.
    """
    art_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
    receipt_check_path = art_dir / "T009_uniswapx_primary_receipt_check.json"
    tx_inputs_path = art_dir / "T009_uniswapx_transaction_inputs.json"

    eval_res = evaluate_receipts_and_gas_uncertainty(receipt_check_path, tx_inputs_path)

    assert eval_res["total_records"] == 10
    assert eval_res["native_orders_count"] == 3
    assert eval_res["erc20_orders_count"] == 7
    assert eval_res["min_gas_used"] == 194115
    assert eval_res["max_gas_used"] == 1915318
    assert eval_res["gas_used_spread"] == 1721203
    assert eval_res["gas_product_reconciliation_difference_wei"] == 0

    # Ensure degeneracy was detected and flagged
    deg = eval_res["metric_degeneracy"]
    assert deg["direct_reactor_calls_degenerate"] is True
    assert deg["total_degenerate_metrics"] >= 1
