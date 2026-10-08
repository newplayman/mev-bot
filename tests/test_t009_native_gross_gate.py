"""TEST_ONLY plumbing checks; these constructed reports are never live proof."""
from dataclasses import replace

from tools.chain_census.t009_native_proof_validator import (
    CanonicalProofEvidenceInput,
    ProofValidationReport,
    T009NativeProofValidator,
)
from tools.chain_census.t009_shadowfiller import (
    ActivePendingOrdersQueue,
    NATIVE_TOKEN_ZERO,
    OrderMetadata,
    PoolState,
    ShadowFillerRuntime,
    WETH_ADDR,
    _native_route_output_token,
    get_sqrt_ratio_at_tick,
)


BLOCK = "0x" + "ab" * 32


def identity_report_fixture(block_hash=BLOCK):
    base = T009NativeProofValidator.validate_proof(CanonicalProofEvidenceInput())
    return replace(base, wrapper_identity_valid=True, block_hash_evaluated=block_hash)


def native_order():
    return OrderMetadata(
        order_hash="0xorder",
        swapper="0x1111111111111111111111111111111111111111",
        nonce=1,
        deadline=5000,
        input_token="0x2222222222222222222222222222222222222222",
        output_token=NATIVE_TOKEN_ZERO,
        cosigner_data=(100, NATIVE_TOKEN_ZERO, 0, 0, [1000]),
        base_input=("0x2222222222222222222222222222222222222222", 1000, (0, []), 1000, 0),
        base_output=(NATIVE_TOKEN_ZERO, 1000, (0, [1000]), "0x1111111111111111111111111111111111111111", 1, 0),
        wrapped_output_token=WETH_ADDR,
        has_native_wrapper_proof=True,  # legacy self-declared boolean must be ignored
    )


def test_legacy_boolean_and_wrong_block_typed_report_do_not_route_native():
    order = native_order()
    stale = identity_report_fixture("0x" + "cd" * 32)
    assert _native_route_output_token(order, BLOCK, True, stale) is None
    assert _native_route_output_token(order, BLOCK, True, None) is None


def test_typed_current_identity_and_explicit_gross_mode_map_only_to_wrapped_token():
    order = native_order()
    proof = identity_report_fixture()
    assert isinstance(proof, ProofValidationReport)
    assert _native_route_output_token(order, BLOCK, False, proof) is None
    assert _native_route_output_token(order, BLOCK, True, proof) == WETH_ADDR


def test_preload_uses_same_typed_current_gate_as_quote_route():
    class Catalog:
        def __init__(self):
            self.pairs = []

        def find_direct_pools(self, token_in, token_out):
            self.pairs.append((token_in, token_out))
            return []

        def find_two_hop_candidates(self, token_in, token_out):
            return []

    runtime = ShadowFillerRuntime.__new__(ShadowFillerRuntime)
    runtime.catalog = Catalog()
    order = native_order()
    runtime._state_for_orders([order], BLOCK, native_wrapper_proof=None, allow_wrapped_route_gross_only=True)
    assert runtime.catalog.pairs == []
    runtime._state_for_orders([order], BLOCK, native_wrapper_proof=identity_report_fixture(), allow_wrapped_route_gross_only=True)
    assert runtime.catalog.pairs == [(order.input_token, WETH_ADDR)]


def test_gross_route_keeps_callback_net_unknown_and_quote_missing_reason_clear():
    order = native_order()
    queue = ActivePendingOrdersQueue()
    queue.add_order(order)
    pool = PoolState(
        pool_address="0x3333333333333333333333333333333333333333",
        token0=order.input_token,
        token1=WETH_ADDR,
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=100_000_000,
        unlocked=True,
    )
    records = queue.evaluate_block(
        block_number=101,
        block_hash=BLOCK,
        block_timestamp=1010,
        base_fee=1_000_000_000,
        evaluation_node_epoch=1010.0,
        pools_catalog={pool.pool_address: pool},
        allow_wrapped_route_gross_only=True,
        native_wrapper_proof=identity_report_fixture(),
    )
    assert len(records) == 1
    record = records[0]
    assert record.best_quote_out_raw is not None
    assert record.gross_spread_raw is not None
    assert record.missing_quote_reason is None
    assert record.proven_gas_cost_wei is None
    assert record.gas_status == "GAS_UNMEASURED"
    assert record.net_profit_raw is None
    assert not record.can_claim_net_positive
    assert record.typed_failure_reason == "WRAPPED_ROUTE_GROSS_ONLY_NET_UNPROVEN"
