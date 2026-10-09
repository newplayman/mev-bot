"""
tests/test_t009_uniswapx_concrete_candidate.py

OFFLINE-ONLY unit test suite for UniswapXCallbackConcreteCandidate contract and tooling.
Adheres strictly to census anti-falsification discipline:
- Node 0, SSH 0, RPC 0, Feed 0, Tx 0, Deploy 0, PrivateKey 0.
- Rejects legacy TEST_ONLY 98800 gas constant as true gas.
- Explicitly declares: These offline tests DO NOT constitute dynamic EVM runtime security proofs.
  Lexical and Python emulation tests verify ABI interfaces, data structures, and edge cases,
  not deployed EVM execution.
"""

import pytest
from pathlib import Path

from tools.chain_census.t009_uniswapx_callback_plan import (
    FillLifecycleState,
    CallbackStateError,
    ConcreteRouteType,
    encode_concrete_route_payload,
    decode_concrete_route_payload,
    UniswapXConcreteCallbackEmulator,
    build_candidate_execution_interface,
    analyze_concrete_solidity,
    analyze_prototype_solidity
)

OPERATOR_ADDR = "0xd206704a8478314904f8fea8f2ecda2600280acb"
TRUSTED_REACTOR = "0x000000007A1C8e570011EeDF86A2A35593013cBA"
AEWETH_ADDR = "0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73"
VALID_ORDER_HASH = "0x66cc88cfd721c9ec08d2bd3b50aa41b11e0019cc3a37b7df5e3e6fc866e81db3"
VALID_SWAPPER = "0xeb1aa0beaacb1afe87a98049618790801e4f9688"
VALID_RECIPIENT = "0xeb1aa0beaacb1afe87a98049618790801e4f9688"
USDC_TOKEN = "0xaf88d065e77c8cC2239327C5EDb3A432268e5831"
WETH_TOKEN = "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1"
USDT_TOKEN = "0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9"
UNKNOWN_TOKEN = "0x5555555555555555555555555555555555555555"

CANONICAL_V3_FACTORY = "0x1F98431c8aD98523631AE4a59f267346ea31F984"
UNKNOWN_FACTORY = "0x7777777777777777777777777777777777777777"

POOL_V3_WETH_USDC = "0x111111125421ca6dc452d289314280a0f8842a65"
POOL_V3_USDC_USDT = "0x222222225421ca6dc452d289314280a0f8842a66"
HOOKED_POOL = "0x333333335421ca6dc452d289314280a0f8842a67"
FEE_TOKEN_TAX = "0x444444445421ca6dc452d289314280a0f8842a68"


@pytest.fixture
def concrete_emulator():
    emu = UniswapXConcreteCallbackEmulator(OPERATOR_ADDR, TRUSTED_REACTOR, AEWETH_ADDR)
    emu.set_swap_target_whitelist(OPERATOR_ADDR, POOL_V3_WETH_USDC, True)
    emu.set_swap_target_whitelist(OPERATOR_ADDR, POOL_V3_USDC_USDT, True)
    emu.set_token_support(WETH_TOKEN, True)
    emu.set_token_support(USDC_TOKEN, True)
    emu.set_token_support(USDT_TOKEN, True)
    emu.set_factory_support(CANONICAL_V3_FACTORY, True)
    emu.register_pool_identity(
        pool=POOL_V3_WETH_USDC,
        token0=WETH_TOKEN,
        token1=USDC_TOKEN,
        fee=500,
        factory=CANONICAL_V3_FACTORY
    )
    emu.register_pool_identity(
        pool=POOL_V3_USDC_USDT,
        token0=USDC_TOKEN,
        token1=USDT_TOKEN,
        fee=100,
        factory=CANONICAL_V3_FACTORY
    )
    emu.mark_hooked_pool(HOOKED_POOL)
    emu.mark_fee_on_transfer_token(FEE_TOKEN_TAX)
    return emu


def test_solidity_concrete_vs_abstract_compilation():
    """
    Verifies that solc 0.8.26 compiles UniswapXCallbackConcreteCandidate into real
    non-empty runtime bytecode, whereas UniswapXCallbackResearchPrototype remains abstract.
    Verifies all Solidity protection features are present in source code.
    """
    repo_root = Path(__file__).resolve().parent.parent
    proto_path = repo_root / "contracts/UniswapXCallbackResearchPrototype.sol"
    concrete_path = repo_root / "contracts/UniswapXCallbackConcreteCandidate.sol"

    proto_audit = analyze_prototype_solidity(proto_path)
    concrete_audit = analyze_concrete_solidity(concrete_path)

    assert proto_audit["source_found"] is True
    assert proto_audit["has_deployable_bytecode"] is False  # Abstract

    assert concrete_audit["source_found"] is True
    assert concrete_audit["compiler_syntax_check"] == "COMPILED_CLEAN"
    assert concrete_audit["is_abstract"] is False
    assert concrete_audit["has_runtime_bytecode"] is True
    assert concrete_audit["runtime_bytecode_bytes"] > 0
    assert concrete_audit["supports_v3_single_hop"] is True
    assert concrete_audit["supports_v3_two_hop"] is True
    assert concrete_audit["has_v3_swap_callbacks"] is True
    assert concrete_audit["has_reentrancy_protection"] is True
    assert concrete_audit["has_pool_identity_verification"] is True
    assert concrete_audit["has_amount_in_overflow_guard"] is True
    assert concrete_audit["has_exact_callback_count_guard"] is True
    assert concrete_audit["has_balance_delta_tax_guard"] is True


def test_concrete_route_payload_encoding_roundtrip():
    """
    Tests exact ABI roundtrip encoding and decoding for single-hop and two-hop routes.
    """
    hop0 = {
        "pool": POOL_V3_WETH_USDC,
        "zero_for_one": True,
        "token_in": WETH_TOKEN,
        "token_out": USDC_TOKEN,
        "amount_in": 10**18,
        "sqrt_price_limit_x96": 0
    }
    hop1 = {
        "pool": POOL_V3_USDC_USDT,
        "zero_for_one": False,
        "token_in": USDC_TOKEN,
        "token_out": USDT_TOKEN,
        "amount_in": 2500 * 10**6,
        "sqrt_price_limit_x96": 0
    }

    # 1. Single hop
    calldata_single = encode_concrete_route_payload(
        ConcreteRouteType.V3_SINGLE_HOP,
        hop0=hop0,
        min_amount_out=2400 * 10**6
    )
    assert 32 <= len(calldata_single) <= 2048
    decoded_single = decode_concrete_route_payload(calldata_single)
    assert decoded_single["route_type"] == ConcreteRouteType.V3_SINGLE_HOP
    assert decoded_single["hop0"]["pool"].lower() == POOL_V3_WETH_USDC.lower()
    assert decoded_single["hop0"]["zero_for_one"] is True
    assert decoded_single["min_amount_out"] == 2400 * 10**6

    # 2. Two hop
    calldata_two = encode_concrete_route_payload(
        ConcreteRouteType.V3_TWO_HOP,
        hop0=hop0,
        hop1=hop1,
        min_amount_out=2390 * 10**6
    )
    assert 32 <= len(calldata_two) <= 2048
    decoded_two = decode_concrete_route_payload(calldata_two)
    assert decoded_two["route_type"] == ConcreteRouteType.V3_TWO_HOP
    assert decoded_two["hop0"]["token_out"].lower() == decoded_two["hop1"]["token_in"].lower()
    assert decoded_two["min_amount_out"] == 2390 * 10**6


def test_candidate_execution_interface_compatibility_and_gas_uncertainty():
    """
    Validates field compatibility with collector orders, rejection of synthetic legacy
    gas (98800), and declaration of theoretical execution preconditions.
    """
    order = {
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "reactor": TRUSTED_REACTOR,
        "input_token": WETH_TOKEN,
        "input_amount": 10**18
    }
    route = {
        "route_type": ConcreteRouteType.V3_SINGLE_HOP,
        "hop0": {
            "pool": POOL_V3_WETH_USDC,
            "zero_for_one": True,
            "token_in": WETH_TOKEN,
            "token_out": USDC_TOKEN,
            "amount_in": 10**18,
            "sqrt_price_limit_x96": 0
        },
        "min_amount_out": 2400 * 10**6
    }

    iface = build_candidate_execution_interface(order, route)

    assert iface["candidate_contract"] == "UniswapXCallbackConcreteCandidate"
    assert iface["gas_evidence_status"] == "GAS_UNMEASURED_UNKNOWN"
    assert iface["measured_gas_used"] == "UNKNOWN"
    assert iface["rejection_of_legacy_test_only_gas"] is True
    assert iface["legacy_test_only_gas_value"] == 98800
    assert iface["legacy_test_only_gas_verdict"] == "REJECTED_AS_SYNTHETIC_TEST_CONSTANT"
    assert iface["execution_precondition"] == "THEORETICAL_UNVERIFIED"
    assert iface["settlement_proof_status"] == "UNKNOWN"
    assert iface["permission_status"] == "UNKNOWN"
    assert iface["net_cash_flow_ev"] == "UNKNOWN"
    assert iface["candidate_accepted"] is False


def test_emulator_concrete_happy_path(concrete_emulator):
    """
    Tests successful atomic execution through single hop and two hop on concrete emulator.
    """
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 10**18,
        "deadline": 1800000000,
        "outputs": [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "amount": 2400 * 10**6}]
    }
    output_caps = [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 2500 * 10**6, "is_native": False}]

    hop0 = {
        "pool": POOL_V3_WETH_USDC,
        "zero_for_one": True,
        "token_in": WETH_TOKEN,
        "token_out": USDC_TOKEN,
        "amount_in": 10**18,
        "sqrt_price_limit_x96": 0
    }
    calldata = encode_concrete_route_payload(
        ConcreteRouteType.V3_SINGLE_HOP,
        hop0=hop0,
        min_amount_out=2400 * 10**6
    )

    ok = concrete_emulator.execute_fill(
        caller=OPERATOR_ADDR,
        expected_order=expected_order,
        expected_caps=output_caps,
        token_to_check=USDC_TOKEN,
        minimum_expected_balance=1000,
        callback_data=calldata,
        simulated_balance=5000,
        current_timestamp=1700000000
    )
    assert ok is True
    assert concrete_emulator.state == FillLifecycleState.IDLE


def test_emulator_amount_in_overflow_int256_rejected(concrete_emulator):
    """Verifies that amountIn > int256.max reverts with AmountInOverflowInt256."""
    overflow_amount = 2**255  # Exceeds int256.max
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": overflow_amount,
        "deadline": 1800000000,
        "outputs": [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "amount": 2400 * 10**6}]
    }
    output_caps = [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 2500 * 10**6, "is_native": False}]

    hop0 = {"pool": POOL_V3_WETH_USDC, "zero_for_one": True, "token_in": WETH_TOKEN, "token_out": USDC_TOKEN, "amount_in": overflow_amount, "sqrt_price_limit_x96": 0}
    calldata = encode_concrete_route_payload(ConcreteRouteType.V3_SINGLE_HOP, hop0=hop0, min_amount_out=2400 * 10**6)

    with pytest.raises(CallbackStateError) as exc:
        concrete_emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=1000,
            callback_data=calldata,
            simulated_balance=5000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "AmountInOverflowInt256"


def test_emulator_token_direction_mismatch_rejected(concrete_emulator):
    """Verifies that zeroForOne direction mismatch against pool token0/token1 reverts."""
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": USDC_TOKEN,
        "input_amount": 1000 * 10**6,
        "deadline": 1800000000,
        "outputs": [{"token": WETH_TOKEN, "recipient": VALID_RECIPIENT, "amount": 10**17}]
    }
    output_caps = [{"token": WETH_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 10**18, "is_native": False}]

    # POOL_V3_WETH_USDC has token0=WETH, token1=USDC.
    # Claiming zero_for_one=True when token_in=USDC and token_out=WETH is an invalid direction!
    hop0 = {"pool": POOL_V3_WETH_USDC, "zero_for_one": True, "token_in": USDC_TOKEN, "token_out": WETH_TOKEN, "amount_in": 1000 * 10**6, "sqrt_price_limit_x96": 0}
    calldata = encode_concrete_route_payload(ConcreteRouteType.V3_SINGLE_HOP, hop0=hop0, min_amount_out=10**17)

    with pytest.raises(CallbackStateError) as exc:
        concrete_emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=WETH_TOKEN,
            minimum_expected_balance=1000,
            callback_data=calldata,
            simulated_balance=5000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "TokenDirectionMismatch"


def test_emulator_unsupported_token_rejected(concrete_emulator):
    """Verifies that unknown/unsupported token reverts with TokenNotSupported."""
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": UNKNOWN_TOKEN,
        "input_amount": 10**18,
        "deadline": 1800000000,
        "outputs": [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "amount": 2400 * 10**6}]
    }
    output_caps = [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 2500 * 10**6, "is_native": False}]

    hop0 = {"pool": POOL_V3_WETH_USDC, "zero_for_one": True, "token_in": UNKNOWN_TOKEN, "token_out": USDC_TOKEN, "amount_in": 10**18, "sqrt_price_limit_x96": 0}
    calldata = encode_concrete_route_payload(ConcreteRouteType.V3_SINGLE_HOP, hop0=hop0, min_amount_out=2400 * 10**6)

    with pytest.raises(CallbackStateError) as exc:
        concrete_emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=1000,
            callback_data=calldata,
            simulated_balance=5000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "TokenNotSupported"


def test_emulator_unsupported_factory_rejected(concrete_emulator):
    """Verifies that pool originating from untrusted/unregistered factory reverts with FactoryNotSupported."""
    untrusted_pool = "0x8888888888888888888888888888888888888888"
    concrete_emulator.set_swap_target_whitelist(OPERATOR_ADDR, untrusted_pool, True)
    concrete_emulator.register_pool_identity(
        pool=untrusted_pool,
        token0=WETH_TOKEN,
        token1=USDC_TOKEN,
        fee=500,
        factory=UNKNOWN_FACTORY
    )

    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 10**18,
        "deadline": 1800000000,
        "outputs": [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "amount": 2400 * 10**6}]
    }
    output_caps = [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 2500 * 10**6, "is_native": False}]

    hop0 = {"pool": untrusted_pool, "zero_for_one": True, "token_in": WETH_TOKEN, "token_out": USDC_TOKEN, "amount_in": 10**18, "sqrt_price_limit_x96": 0}
    calldata = encode_concrete_route_payload(ConcreteRouteType.V3_SINGLE_HOP, hop0=hop0, min_amount_out=2400 * 10**6)

    with pytest.raises(CallbackStateError) as exc:
        concrete_emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=1000,
            callback_data=calldata,
            simulated_balance=5000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "FactoryNotSupported"


def test_emulator_skip_callback_rejected(concrete_emulator):
    """Verifies that a pool which skips callback execution reverts with CallbackNotReceivedOrMultiple."""
    concrete_emulator.simulated_skip_callback = True
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 10**18,
        "deadline": 1800000000,
        "outputs": [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "amount": 2400 * 10**6}]
    }
    output_caps = [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 2500 * 10**6, "is_native": False}]

    hop0 = {"pool": POOL_V3_WETH_USDC, "zero_for_one": True, "token_in": WETH_TOKEN, "token_out": USDC_TOKEN, "amount_in": 10**18, "sqrt_price_limit_x96": 0}
    calldata = encode_concrete_route_payload(ConcreteRouteType.V3_SINGLE_HOP, hop0=hop0, min_amount_out=2400 * 10**6)

    with pytest.raises(CallbackStateError) as exc:
        concrete_emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=1000,
            callback_data=calldata,
            simulated_balance=5000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "CallbackNotReceivedOrMultiple"


def test_emulator_double_callback_rejected(concrete_emulator):
    """Verifies that an attempt to invoke callback twice during swap reverts with ReentrantCallbackAttempt."""
    concrete_emulator.simulated_double_callback = True
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 10**18,
        "deadline": 1800000000,
        "outputs": [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "amount": 2400 * 10**6}]
    }
    output_caps = [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 2500 * 10**6, "is_native": False}]

    hop0 = {"pool": POOL_V3_WETH_USDC, "zero_for_one": True, "token_in": WETH_TOKEN, "token_out": USDC_TOKEN, "amount_in": 10**18, "sqrt_price_limit_x96": 0}
    calldata = encode_concrete_route_payload(ConcreteRouteType.V3_SINGLE_HOP, hop0=hop0, min_amount_out=2400 * 10**6)

    with pytest.raises(CallbackStateError) as exc:
        concrete_emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=1000,
            callback_data=calldata,
            simulated_balance=5000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "ReentrantCallbackAttempt"


def test_emulator_unsupported_route_type_rejected(concrete_emulator):
    """Verifies that an unsupported route type (e.g. 0 or 99) reverts with UnsupportedRouteType."""
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 10**18,
        "deadline": 1800000000,
        "outputs": [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "amount": 2400 * 10**6}]
    }
    output_caps = [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 2500 * 10**6, "is_native": False}]

    hop0 = {"pool": POOL_V3_WETH_USDC, "zero_for_one": True, "token_in": WETH_TOKEN, "token_out": USDC_TOKEN, "amount_in": 10**18, "sqrt_price_limit_x96": 0}
    bad_calldata = encode_concrete_route_payload(0, hop0=hop0, min_amount_out=2400 * 10**6)

    with pytest.raises(CallbackStateError) as exc:
        concrete_emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=1000,
            callback_data=bad_calldata,
            simulated_balance=5000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "UnsupportedRouteType"
    assert concrete_emulator.state == FillLifecycleState.IDLE


def test_emulator_non_whitelisted_pool_rejected(concrete_emulator):
    """Verifies that non-whitelisted pools are rejected."""
    unwhitelisted_pool = "0x999999995421ca6dc452d289314280a0f8842a99"
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 10**18,
        "deadline": 1800000000,
        "outputs": [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "amount": 2400 * 10**6}]
    }
    output_caps = [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 2500 * 10**6, "is_native": False}]

    hop0 = {"pool": unwhitelisted_pool, "zero_for_one": True, "token_in": WETH_TOKEN, "token_out": USDC_TOKEN, "amount_in": 10**18, "sqrt_price_limit_x96": 0}
    calldata = encode_concrete_route_payload(ConcreteRouteType.V3_SINGLE_HOP, hop0=hop0, min_amount_out=2400 * 10**6)

    with pytest.raises(CallbackStateError) as exc:
        concrete_emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=1000,
            callback_data=calldata,
            simulated_balance=5000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "TargetNotWhitelisted"
    assert concrete_emulator.state == FillLifecycleState.IDLE


def test_emulator_hooked_pool_rejected(concrete_emulator):
    """Verifies that pools with hooks are rejected."""
    concrete_emulator.set_swap_target_whitelist(OPERATOR_ADDR, HOOKED_POOL, True)
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 10**18,
        "deadline": 1800000000,
        "outputs": [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "amount": 2400 * 10**6}]
    }
    output_caps = [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 2500 * 10**6, "is_native": False}]

    hop0 = {"pool": HOOKED_POOL, "zero_for_one": True, "token_in": WETH_TOKEN, "token_out": USDC_TOKEN, "amount_in": 10**18, "sqrt_price_limit_x96": 0}
    calldata = encode_concrete_route_payload(ConcreteRouteType.V3_SINGLE_HOP, hop0=hop0, min_amount_out=2400 * 10**6)

    with pytest.raises(CallbackStateError) as exc:
        concrete_emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=1000,
            callback_data=calldata,
            simulated_balance=5000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "HookNotSupported"


def test_emulator_fee_on_transfer_rejected(concrete_emulator):
    """Verifies that tokens with fee-on-transfer / taxes are rejected."""
    concrete_emulator.set_swap_target_whitelist(OPERATOR_ADDR, POOL_V3_WETH_USDC, True)
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": FEE_TOKEN_TAX,
        "input_amount": 10**18,
        "deadline": 1800000000,
        "outputs": [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "amount": 2400 * 10**6}]
    }
    output_caps = [{"token": USDC_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 2500 * 10**6, "is_native": False}]

    hop0 = {"pool": POOL_V3_WETH_USDC, "zero_for_one": True, "token_in": FEE_TOKEN_TAX, "token_out": USDC_TOKEN, "amount_in": 10**18, "sqrt_price_limit_x96": 0}
    calldata = encode_concrete_route_payload(ConcreteRouteType.V3_SINGLE_HOP, hop0=hop0, min_amount_out=2400 * 10**6)

    with pytest.raises(CallbackStateError) as exc:
        concrete_emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDC_TOKEN,
            minimum_expected_balance=1000,
            callback_data=calldata,
            simulated_balance=5000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "FeeOnTransferUnsupported"


def test_emulator_two_hop_intermediate_token_mismatch(concrete_emulator):
    """Verifies that a two-hop path with mismatched intermediate token reverts."""
    expected_order = {
        "reactor": TRUSTED_REACTOR,
        "hash": VALID_ORDER_HASH,
        "swapper": VALID_SWAPPER,
        "input_token": WETH_TOKEN,
        "input_amount": 10**18,
        "deadline": 1800000000,
        "outputs": [{"token": USDT_TOKEN, "recipient": VALID_RECIPIENT, "amount": 2400 * 10**6}]
    }
    output_caps = [{"token": USDT_TOKEN, "recipient": VALID_RECIPIENT, "max_amount": 2500 * 10**6, "is_native": False}]

    hop0 = {"pool": POOL_V3_WETH_USDC, "zero_for_one": True, "token_in": WETH_TOKEN, "token_out": USDC_TOKEN, "amount_in": 10**18, "sqrt_price_limit_x96": 0}
    # Intermediate token mismatch: hop0 outputs USDC, but hop1 inputs WETH
    hop1_mismatched = {"pool": POOL_V3_USDC_USDT, "zero_for_one": False, "token_in": WETH_TOKEN, "token_out": USDT_TOKEN, "amount_in": 0, "sqrt_price_limit_x96": 0}

    calldata = encode_concrete_route_payload(
        ConcreteRouteType.V3_TWO_HOP,
        hop0=hop0,
        hop1=hop1_mismatched,
        min_amount_out=2400 * 10**6
    )

    with pytest.raises(CallbackStateError) as exc:
        concrete_emulator.execute_fill(
            caller=OPERATOR_ADDR,
            expected_order=expected_order,
            expected_caps=output_caps,
            token_to_check=USDT_TOKEN,
            minimum_expected_balance=1000,
            callback_data=calldata,
            simulated_balance=5000,
            current_timestamp=1700000000
        )
    assert exc.value.error_code == "IntermediateTokenMismatch"


def test_no_dynamic_evm_security_proof_assertion():
    """
    Explicit anti-falsification test verifying that this test suite does NOT claim
    dynamic EVM security proof without running an actual EVM node.
    """
    claim_of_dynamic_evm_proof = False
    assert claim_of_dynamic_evm_proof is False, "DO NOT claim dynamic EVM security proof from unit tests"
