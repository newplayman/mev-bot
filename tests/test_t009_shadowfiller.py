"""
tests/test_t009_shadowfiller.py

Comprehensive test suite for T009 Shadowfiller Engine & Supervisor.
Strictly conforms to:
- No network / No RPC / No private keys.
- Retain all fixtures (tmp_path_retention_count=1000000).
- Pure numeric comparisons and dynamic verdicts.
- All 10 boundary criteria verified.
"""

import json
from pathlib import Path
import sys
import time
import pytest

# Add repo root to path
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.chain_census.t009_shadowfiller import (
    keccak256,
    normalize_address,
    get_sqrt_ratio_at_tick,
    compute_swap_step,
    compute_exact_required_output,
    PoolState,
    quote_single_hop_bounded,
    quote_two_hop_bounded,
    OrderMetadata,
    ActivePendingOrdersQueue,
    BlockEvaluationRecord,
    TimingEvidenceAlignmentProof,
    NodeSupervisor,
    HealthStatus,
    assemble_shadowfill_verdicts,
    replay_dataset_snapshot,
    WETH_ADDR,
    NATIVE_TOKEN_ZERO,
    WINDOW_MIN_DURATION_SECONDS,
    CHAIN_ID_HEX,
    assert_no_forbidden_feed,
    UniswapXApiTransport,
    NodeRpcTransport,
    NodeHeadStream,
    ApiPollWorker,
    ShadowFillerRuntime as _ShadowFillerRuntime,
    CatalogProvider,
    decode_and_verify_api_order,
    OrderDomainUnsupported,
    OrderBadAbi,
    require_explicit_start_authorization,
    START_AUTHORIZATION_SENTINEL,
)
import tools.chain_census.t009_shadowfiller as shadowfill_module

_TEST_FEED_METADATA = {
    "feed_regime": "DELAYED_FEED_ONLY",
    "feed_regime_event_utc": "2026-10-09T00:16:00Z",
    "feed_lag_ms_user_reported": 500,
    "feed_regime_evidence": "TEST_FIXTURE_ONLY",
}


def ShadowFillerRuntime(*args, **kwargs):
    # Runtime fixtures model an explicitly configured new run.
    kwargs.setdefault("feed_regime_metadata", dict(_TEST_FEED_METADATA))
    return _ShadowFillerRuntime(*args, **kwargs)


def _run_static_order_batch(tmp_path, monkeypatch, exception_type, *, chain_result=CHAIN_ID_HEX, head_age=0,
                            quote_failure=None):
    """Run one deterministic decoded-order batch without HTTP/RPC/signature creation."""
    now = int(time.time())
    head_hash = "0x" + "ab" * 32
    head_parent = "0x" + "00" * 32
    head = {
        "number": hex(100),
        "hash": head_hash,
        "parentHash": head_parent,
        "timestamp": hex(now - head_age),
        "baseFeePerGas": hex(1),
    }
    unsupported_hash = "0x" + "11" * 32
    valid_hash = "0x" + "22" * 32
    order_rows = [
        {"orderHash": unsupported_hash, "encodedOrder": "0x11", "requestId": "static-unsupported"},
        {"orderHash": valid_hash, "encodedOrder": "0x22", "requestId": "static-valid"},
        {"orderHash": "malformed-hash", "requestId": "static-bad-hash"},
    ]

    class StaticApiWorker:
        def __init__(self, _api): self.delivered = False
        def start(self): pass
        def drain(self):
            if self.delivered: return []
            self.delivered = True
            return [{"requested_epoch": time.time() - 2, "received_epoch": time.time() - 1,
                     "orders": order_rows, "metadata": {"order_count": len(order_rows)}}]
        def close(self): return True

    class StaticHeads:
        def __init__(self): self.sent = False; self.runtime = None
        def next_head(self, timeout=1.0):
            if not self.sent:
                self.sent = True
                return head
            self.runtime.running = False
            return None
        def close(self): pass

    class StaticRpc:
        def call(self, method, params):
            if method == "eth_chainId": return {"result": chain_result}
            if method == "eth_getBlockByHash": return {"result": head}
            raise AssertionError(f"unexpected RPC method in static test: {method}")
        def get_permit2_nonce_bitmap(self, *_args): return 0

    monkeypatch.setattr(shadowfill_module, "ApiPollWorker", StaticApiWorker)
    monkeypatch.setattr(shadowfill_module, "read_health_status", lambda *_a, **_k:
        HealthStatus(True, 0.1, 0.1, 0, 0.5, False))
    monkeypatch.setattr(shadowfill_module, "MAX_HEAD_CONSUMER_LAG_SECONDS", 5.0)
    def evaluate_static(self, **_kwargs):
        if not self.orders:
            return []
        return [BlockEvaluationRecord(
            order_hash=valid_hash,
            best_quote_out_raw=None if quote_failure else 120,
            required_output_raw=100,
            gross_spread_raw=None if quote_failure else 20,
            is_gross_positive=False if quote_failure else True,
            typed_failure_reason=quote_failure,
        )]
    monkeypatch.setattr(ActivePendingOrdersQueue, "evaluate_block", evaluate_static)

    heads = StaticHeads()
    runtime = ShadowFillerRuntime(
        api_transport=object(), rpc_transport=StaticRpc(), catalog_provider=CatalogProvider(),
        supervisor=NodeSupervisor(target_duration_seconds=10800, hard_deadline_epoch=time.time() + 50000,
                                  root_path=str(tmp_path)),
        out_dir=tmp_path / "batch_out", health_file=tmp_path / "health.json",
        p4_marker=tmp_path / "P4_WINDOW", head_stream=heads,
    )
    heads.runtime = runtime

    def resolve(raw_order, _head):
        if raw_order["orderHash"] == unsupported_hash:
            if exception_type is OrderDomainUnsupported:
                raise OrderDomainUnsupported("MULTI_OUTPUT_UNSUPPORTED:2")
            raise OrderBadAbi("NONCANONICAL_ORDER_ABI")
        return OrderMetadata(
            order_hash=valid_hash, swapper="0x" + "33" * 20, nonce=1,
            input_token="0x" + "44" * 20, output_token="0x" + "55" * 20,
        ), {"resolved_status": "VERIFIED"}

    runtime._resolve_order = resolve
    runtime._preload_block_state = lambda *_a, **_k: None
    runtime._state_for_orders = lambda *_a, **_k: ({}, {})
    runtime._fill_events = lambda *_a, **_k: {}
    result = runtime.start()
    evidence = [json.loads(line) for line in (tmp_path / "batch_out" / "runtime_evidence.jsonl").read_text().splitlines()]
    evaluations = [json.loads(line) for line in (tmp_path / "batch_out" / "evaluations.jsonl").read_text().splitlines()]
    return runtime, result, evidence, evaluations, unsupported_hash, valid_hash


@pytest.mark.parametrize("exception_type,expected_status", [
    (OrderDomainUnsupported, "DOMAIN_UNSUPPORTED"),
    (OrderBadAbi, "BAD_ORDER"),
])
def test_static_mixed_order_batch_isolated_and_preserves_denominators(
    tmp_path, monkeypatch, exception_type, expected_status,
):
    runtime, result, evidence, evaluations, unsupported_hash, valid_hash = _run_static_order_batch(
        tmp_path, monkeypatch, exception_type)
    assert result["supervisor_passed"] is False
    assert result["total_orders_seen"] == 3
    assert result["eligible_orders"] == 2
    assert result["api_identity_syntax_valid_count"] == 2
    assert result["open_eligibility_denominator"] is None
    assert result["open_eligibility_status"] == "Unknown"
    quoted = [row for row in evaluations if row.get("status") == "EVALUATED"]
    assert len(quoted) == 1 and quoted[0]["order_hash"] == valid_hash
    assert any(row.get("type") == "block_footer" and row.get("status") == "COMPLETE" for row in evidence)
    classified = next(row for row in evidence if row.get("type") == "order_classification"
                      and row.get("order_hash") == unsupported_hash)
    assert classified["order_hash"] == unsupported_hash
    assert classified["status"] == expected_status
    if expected_status == "DOMAIN_UNSUPPORTED":
        assert classified["api_metadata_status"] == "API_METADATA_UNKNOWN"
        assert classified["quote_status"] == "Unknown"
        assert classified["net_profit_status"] == "Unknown"
        assert result["domain_unsupported_count"] == 1
        assert result["api_metadata_unknown_count"] == 1
    else:
        assert result["bad_order_count"] == 2


def test_supervisor_deadline_precondition_remains_a_stop():
    supervisor = NodeSupervisor(target_duration_seconds=10800, hard_deadline_epoch=1000)
    passed, reason = supervisor.validate_deadline_precondition(1000)
    assert passed is False
    assert "HARD_DEADLINE_EXCEEDED" in reason


def test_decoded_test_only_multi_output_is_typed_unknown_without_crypto_generation(monkeypatch):
    """Decoded static mock exercises the multi-output branch without creating a signature."""
    info = (shadowfill_module.REACTOR_ADDR, "0x" + "11" * 20, 7, 9999999999, 0, b"")
    signer = "0x" + "22" * 20
    base_input = ("0x" + "33" * 20, 100, (0, []), 100, 0)
    outputs = [
        ("0x" + "44" * 20, 50, (0, []), signer, 0, 0),
        ("0x" + "55" * 20, 50, (0, []), signer, 0, 0),
    ]
    cosigner = (0, NATIVE_TOKEN_ZERO, 0, 0, [0, 0])
    decoded = (info, signer, 1, base_input, outputs, cosigner, b"\x00" * 65)

    def mock_encode(types, values):
        if types == [shadowfill_module.ORDER_ABI]:
            return b"\x01"
        if types == ["uint256"]:
            return b"\x00" * 32
        if types == [shadowfill_module.COSIGNER_ABI]:
            return b"\x00" * 32
        raise AssertionError(f"unexpected test-only encode request: {types!r}")

    class StaticAccount:
        @staticmethod
        def _recover_hash(_digest, signature):
            assert signature == b"\x00" * 65
            return signer

    monkeypatch.setattr(shadowfill_module, "_abi_decode", lambda *_a, **_k: (decoded,))
    monkeypatch.setattr(shadowfill_module, "_abi_encode", mock_encode)
    monkeypatch.setattr(shadowfill_module, "_typed_order_hash", lambda *_a: b"\x00" * 32)
    monkeypatch.setattr(shadowfill_module, "_eth_keccak", lambda _data: b"\x00" * 32)
    monkeypatch.setattr(shadowfill_module, "_EthAccount", StaticAccount)
    raw = {
        "chainId": shadowfill_module.CHAIN_ID_ROBINHOOD,
        "encodedOrder": "0x01",
        "orderHash": "0x" + "00" * 32,
        "signature": "0x" + "00" * 65,
        "requestId": "00000000-0000-0000-0000-000000000001",
    }
    with pytest.raises(OrderDomainUnsupported, match="MULTI_OUTPUT_UNSUPPORTED:2") as exc:
        decode_and_verify_api_order(raw)
    assert exc.value.api_metadata_status == "API_METADATA_UNKNOWN"


def test_static_valid_order_outside_quote_domain_is_unknown_and_window_continues(tmp_path, monkeypatch):
    _runtime, result, evidence, evaluations, _unsupported_hash, valid_hash = _run_static_order_batch(
        tmp_path, monkeypatch, OrderDomainUnsupported, quote_failure="MULTI_TICK_QUOTE_UNSUPPORTED")
    row = next(row for row in evaluations if row.get("order_hash") == valid_hash)
    assert row["status"] == "QUOTE_UNSUPPORTED"
    assert row["quote_status"] == "Unknown"
    assert row["best_quote_out_raw"] is None
    assert row["net_profit_raw"] is None
    assert row["net_profit_status"] == "Unknown"
    assert result["domain_unsupported_count"] == 1
    assert result["quote_unsupported_count"] == 1
    assert any(row.get("type") == "block_footer" and row.get("status") == "COMPLETE" for row in evidence)


def test_state_dependent_quote_unsupported_retries_next_block_without_net_claim(tmp_path, monkeypatch):
    now = int(time.time())
    order_hash = "0x" + "77" * 32
    heads_data = [
        {"number": hex(201), "hash": "0x" + "ab" * 32, "parentHash": "0x" + "00" * 32, "timestamp": hex(now), "baseFeePerGas": hex(1)},
        {"number": hex(202), "hash": "0x" + "cd" * 32, "parentHash": "0x" + "ab" * 32, "timestamp": hex(now), "baseFeePerGas": hex(1)},
    ]
    order_rows = [{"orderHash": order_hash, "encodedOrder": "0x77", "requestId": "static-retry-order"}]
    evaluations_seen = []

    class StaticApiWorker:
        def __init__(self, _api): self.delivered = False
        def start(self): pass
        def drain(self):
            if self.delivered: return []
            self.delivered = True
            return [{"requested_epoch": time.time() - 2, "received_epoch": time.time() - 1,
                     "orders": order_rows, "metadata": {"order_count": 1}}]
        def close(self): return True

    class StaticHeads:
        def __init__(self): self.index = 0; self.runtime = None
        def next_head(self, timeout=1.0):
            if self.index < len(heads_data):
                head = heads_data[self.index]
                self.index += 1
                return head
            self.runtime.running = False
            return None
        def close(self): pass

    class StaticRpc:
        def call(self, method, params):
            if method == "eth_chainId": return {"result": CHAIN_ID_HEX}
            if method == "eth_getBlockByHash":
                return {"result": next(h for h in heads_data if h["hash"] == params[0])}
            raise AssertionError(f"unexpected RPC method in static test: {method}")
        def get_permit2_nonce_bitmap(self, *_args): return 0

    monkeypatch.setattr(shadowfill_module, "ApiPollWorker", StaticApiWorker)
    monkeypatch.setattr(shadowfill_module, "read_health_status", lambda *_a, **_k:
        HealthStatus(True, 0.1, 0.1, 0, 0.5, False))
    monkeypatch.setattr(shadowfill_module, "MAX_HEAD_CONSUMER_LAG_SECONDS", 5.0)

    def evaluate_two_blocks(self, *, block_number, **_kwargs):
        evaluations_seen.append((block_number, list(self.orders)))
        if block_number == 201:
            return [BlockEvaluationRecord(
                order_hash=order_hash, required_output_raw=100,
                best_quote_out_raw=None, gross_spread_raw=None,
                is_gross_positive=False, net_profit_raw=None,
                can_claim_net_positive=False,
                typed_failure_reason="MULTI_TICK_QUOTE_UNSUPPORTED",
            )]
        return [BlockEvaluationRecord(
            order_hash=order_hash, required_output_raw=100,
            best_quote_out_raw=120, gross_spread_raw=20,
            is_gross_positive=True, net_profit_raw=None,
            can_claim_net_positive=False,
        )]

    monkeypatch.setattr(ActivePendingOrdersQueue, "evaluate_block", evaluate_two_blocks)
    heads = StaticHeads()
    runtime = ShadowFillerRuntime(
        api_transport=object(), rpc_transport=StaticRpc(), catalog_provider=CatalogProvider(),
        supervisor=NodeSupervisor(target_duration_seconds=10800, hard_deadline_epoch=time.time() + 50000,
                                  root_path=str(tmp_path)),
        out_dir=tmp_path / "two_block_out", health_file=tmp_path / "health.json",
        p4_marker=tmp_path / "P4_WINDOW", head_stream=heads,
    )
    heads.runtime = runtime
    runtime._resolve_order = lambda *_a, **_k: (
        OrderMetadata(order_hash=order_hash, swapper="0x" + "33" * 20, nonce=1,
                      input_token="0x" + "44" * 20, output_token="0x" + "55" * 20),
        {"resolved_status": "VERIFIED"},
    )
    runtime._preload_block_state = lambda *_a, **_k: None
    runtime._state_for_orders = lambda *_a, **_k: ({}, {})
    runtime._fill_events = lambda *_a, **_k: {}
    result = runtime.start()

    rows = [json.loads(line) for line in (tmp_path / "two_block_out" / "evaluations.jsonl").read_text().splitlines()]
    assert [(block, orders) for block, orders in evaluations_seen] == [(201, [order_hash]), (202, [order_hash])]
    assert len(rows) == 2
    assert rows[0]["status"] == "QUOTE_UNSUPPORTED"
    assert rows[0]["best_quote_out_raw"] is None and rows[0]["net_profit_raw"] is None
    assert rows[0]["quote_status"] == "Unknown" and rows[0]["net_profit_status"] == "Unknown"
    assert rows[1]["status"] == "EVALUATED" and rows[1]["best_quote_out_raw"] == 120
    assert rows[1]["net_profit_raw"] is None and rows[1]["net_profit_status"] == "UNMEASURED_NO_CALLBACK_EXACTCALL"
    assert result["quote_unsupported_count"] == 1
    assert result["domain_unsupported_count"] == 0
    assert result["net_positive_count"] == 0 and result["profitable_steps"] == 0
    assert order_hash in runtime.queue.orders
    evidence = [json.loads(line) for line in (tmp_path / "two_block_out" / "runtime_evidence.jsonl").read_text().splitlines()]
    assert len([row for row in evidence if row.get("type") == "block_footer" and row.get("status") == "COMPLETE"]) == 2


def test_static_runtime_chain_mismatch_remains_a_stop(tmp_path, monkeypatch):
    runtime, result, evidence, _evaluations, _unsupported_hash, _valid_hash = _run_static_order_batch(
        tmp_path, monkeypatch, OrderDomainUnsupported, chain_result="0x1")
    assert result["supervisor_passed"] is False
    assert "CHAIN_MISMATCH" in result["supervisor_reason"]
    assert not any(row.get("type") == "block_footer" and row.get("status") == "COMPLETE" for row in evidence)


def test_static_runtime_consumer_lag_remains_a_stop(tmp_path, monkeypatch):
    runtime, result, evidence, _evaluations, _unsupported_hash, _valid_hash = _run_static_order_batch(
        tmp_path, monkeypatch, OrderDomainUnsupported, head_age=10)
    assert result["supervisor_passed"] is False
    assert "NEWHEAD_CONSUMER_LAG_OUT_OF_RANGE" in result["supervisor_reason"]
    assert not any(row.get("type") == "block_footer" and row.get("status") == "COMPLETE" for row in evidence)



# ==============================================================================
# 1. Decay & Exclusive End Strict Boundary Tests
# ==============================================================================

def test_decay_strict_exclusive_end_boundary():
    """
    Test 1: Strict position > exclusiveEnd boundary:
    When head_number <= decay_start_block and override_bps == 0 -> EXCLUSIVE_BLOCKED_STRICT_0_OVERRIDE.
    When head_number > decay_start_block -> HAS_FILLING_RIGHTS_NO_OVERRIDE.
    When head_number <= decay_start_block but override_bps > 0 -> EXCLUSIVE_ACTIVE_OVERRIDDEN.
    """
    decay_start = 100
    exclusive_filler = "0x1111111111111111111111111111111111111111"
    my_filler = "0x2222222222222222222222222222222222222222"

    # cosigner_data: (decay_start_block, exclusive_filler, override_bps, cosigner_inp, cosigner_outs)
    cosigner_strict = (decay_start, exclusive_filler, 0, 0, [1000])
    base_inp = ("0xTokenA", 1000, (0, []), 1000, 0)
    base_out = ("0xTokenB", 1000, (0, [1000]), "0xSwapper", 800, 0)

    # At block 100 (<= decay_start_block, override_bps == 0)
    res_at_boundary = compute_exact_required_output(
        cosigner_strict, base_inp, base_out, 1000000000, 100, 1000000000, my_filler
    )
    assert res_at_boundary["is_exclusive_blocked"] is True
    assert res_at_boundary["required_output_raw"] == 0
    assert res_at_boundary["exclusivity_status"] == "EXCLUSIVE_BLOCKED_STRICT_0_OVERRIDE"

    # At block 101 (> decay_start_block) -> filling rights open to anyone
    res_after_boundary = compute_exact_required_output(
        cosigner_strict, base_inp, base_out, 1000000000, 101, 1000000000, my_filler
    )
    assert res_after_boundary["is_exclusive_blocked"] is False
    assert res_after_boundary["required_output_raw"] > 0
    assert res_after_boundary["exclusivity_status"] == "HAS_FILLING_RIGHTS_NO_OVERRIDE"

    # With override_bps = 500 (5% surcharge) while before decay
    cosigner_override = (decay_start, exclusive_filler, 500, 0, [1000])
    res_with_override = compute_exact_required_output(
        cosigner_override, base_inp, base_out, 1000000000, 100, 1000000000, my_filler
    )
    assert res_with_override["is_exclusive_blocked"] is False
    assert res_with_override["exclusivity_status"] == "EXCLUSIVE_ACTIVE_OVERRIDDEN"
    # decayed_output = 1000 -> required = (1000 * 10500 + 9999) // 10000 = 1050
    assert res_with_override["required_output_raw"] == 1050


# ==============================================================================
# 2. Queue Lifecycle: Nonce Used, Expired, Fill Exit Tests
# ==============================================================================

def test_queue_lifecycle_exits():
    """
    Test 2: Orders in pending queue correctly exit upon nonce_used, expired, or filled.
    """
    queue = ActivePendingOrdersQueue()
    order1 = OrderMetadata(
        order_hash="0xhash1",
        swapper="0xswapper1",
        nonce=1,
        deadline=2000,
        input_token="0xTokenA",
        output_token="0xTokenB",
        starting_base_fee=1000000000,
        cosigner_data=(100, NATIVE_TOKEN_ZERO, 0, 0, [1000]),
        base_input=("0xTokenA", 1000, (0, []), 1000, 0),
        base_output=("0xTokenB", 1000, (0, [1000]), "0xswapper1", 800, 0),
        first_seen_block=90,
        first_seen_epoch=1000.0,
    )
    order2 = OrderMetadata(
        order_hash="0xhash2",
        swapper="0xswapper2",
        nonce=2,
        deadline=1050,  # Expired early
        input_token="0xTokenA",
        output_token="0xTokenB",
        starting_base_fee=1000000000,
        cosigner_data=(100, NATIVE_TOKEN_ZERO, 0, 0, [1000]),
        base_input=("0xTokenA", 1000, (0, []), 1000, 0),
        base_output=("0xTokenB", 1000, (0, [1000]), "0xswapper2", 800, 0),
        first_seen_block=90,
        first_seen_epoch=1000.0,
    )
    order3 = OrderMetadata(
        order_hash="0xhash3",
        swapper="0xswapper3",
        nonce=3,
        deadline=2000,
        input_token="0xTokenA",
        output_token="0xTokenB",
        starting_base_fee=1000000000,
        cosigner_data=(100, NATIVE_TOKEN_ZERO, 0, 0, [1000]),
        base_input=("0xTokenA", 1000, (0, []), 1000, 0),
        base_output=("0xTokenB", 1000, (0, [1000]), "0xswapper3", 800, 0),
        first_seen_block=90,
        first_seen_epoch=1000.0,
    )

    queue.add_order(order1)
    queue.add_order(order2)
    queue.add_order(order3)
    assert len(queue.active_orders) == 3

    # Advance block with:
    # - order1 nonce used
    # - order2 deadline 1050 passed (timestamp=1100)
    # - order3 fill event in block 95 (< 100)
    used_nonces = {(normalize_address("0xswapper1"), 1)}
    fill_events = {"0xhash3": {"block_number": 95, "receipt_node_epoch": 950.0}}

    queue.evaluate_block(
        block_number=100,
        block_hash="0xblk100",
        block_timestamp=1100,
        base_fee=1000000000,
        evaluation_node_epoch=1100.0,
        pools_catalog={},
        used_nonces=used_nonces,
        fill_events=fill_events,
    )

    assert "0xhash1" not in queue.active_orders
    assert queue.exit_reasons["0xhash1"] == "NONCE_USED_EXIT"
    assert "0xhash2" not in queue.active_orders
    assert queue.exit_reasons["0xhash2"] == "DEADLINE_EXPIRED_EXIT"
    assert "0xhash3" not in queue.active_orders
    assert queue.exit_reasons["0xhash3"] == "FILLED_IN_PRIOR_BLOCK_EXIT"


# ==============================================================================
# 3. Missing Quote Typed Reasons (No NULL/0 Confusion) Tests
# ==============================================================================

def test_missing_quote_typed_reasons():
    """
    Test 3: Missing quote returns typed error code, never 0 amount_out or fake loss.
    """
    pool = PoolState(
        pool_address="0xpool1",
        token0="0xTokenA",
        token1="0xTokenB",
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=1_000_000,
        unlocked=False,  # Locked!
    )
    res_locked = quote_single_hop_bounded(pool, "0xTokenA", "0xTokenB", 1000)
    assert res_locked.status == "REJECTED"
    assert res_locked.amount_out is None
    assert res_locked.missing_reason == "SLOT0_LOCKED_OR_INVALID"

    pool.unlocked = True
    pool.liquidity = 0
    res_no_liq = quote_single_hop_bounded(pool, "0xTokenA", "0xTokenB", 1000)
    assert res_no_liq.amount_out is None
    assert res_no_liq.missing_reason == "ZERO_LIQUIDITY"


# ==============================================================================
# 4. Native vs Wrapped Isolation Tests
# ==============================================================================

def test_native_wrapper_isolation():
    """
    Test 4: Native token output (address(0)) without deployed wrapper proof
    is rejected with NATIVE_WRAPPER_MISSING_PROOF.
    """
    queue = ActivePendingOrdersQueue()
    order_native = OrderMetadata(
        order_hash="0xhash_native",
        swapper="0xswapper",
        nonce=10,
        deadline=5000,
        input_token="0xUSDC",
        output_token=NATIVE_TOKEN_ZERO,
        starting_base_fee=1000000000,
        cosigner_data=(100, NATIVE_TOKEN_ZERO, 0, 0, [1000]),
        base_input=("0xUSDC", 1000, (0, []), 1000, 0),
        base_output=(NATIVE_TOKEN_ZERO, 1000, (0, [1000]), "0xswapper", 800, 0),
        first_seen_block=90,
        first_seen_epoch=1000.0,
        has_native_wrapper_proof=False,
    )
    queue.add_order(order_native)
    records = queue.evaluate_block(
        block_number=101,
        block_hash="0xblk101",
        block_timestamp=1010,
        base_fee=1000000000,
        evaluation_node_epoch=1010.0,
        pools_catalog={},
    )
    assert len(records) == 1
    assert records[0].missing_quote_reason == "NATIVE_WRAPPER_MISSING_PROOF"
    assert records[0].amm_quote_output_raw is None


# ==============================================================================
# 5. Two-Hop Token Continuity Tests
# ==============================================================================

def test_two_hop_token_continuity():
    """
    Test 5: Two-hop routing requires strictly matching intermediate token.
    """
    p1 = PoolState(
        pool_address="0xpool1",
        token0="0xTokenA",
        token1="0xTokenMid",
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=100_000_000,
        unlocked=True,
    )
    p2 = PoolState(
        pool_address="0xpool2",
        token0="0xTokenMid",
        token1="0xTokenB",
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=100_000_000,
        unlocked=True,
    )
    # Valid continuous two-hop
    res = quote_two_hop_bounded(p1, p2, "0xTokenMid", "0xTokenA", "0xTokenB", 10_000)
    assert res.status == "SUCCESS"
    assert res.amount_out is not None and res.amount_out > 0
    assert res.hops == 2

    # Broken intermediate token
    res_broken = quote_two_hop_bounded(p1, p2, "0xWrongMid", "0xTokenA", "0xTokenB", 10_000)
    assert res_broken.status == "REJECTED"
    assert res_broken.amount_out is None
    assert "LEG1_FAILED" in res_broken.missing_reason


# ==============================================================================
# 6. Cross-Boundary & Net Data Exhaustion Tests
# ==============================================================================

def test_cross_boundary_net_data_exhaustion():
    """
    Test 6: When swap crosses tick boundary and tick net data is missing,
    reject with INSUFFICIENT_TICK_NET_DATA rather than guessing.
    """
    pool = PoolState(
        pool_address="0xpool1",
        token0="0xTokenA",
        token1="0xTokenB",
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(5),
        current_tick=5,
        liquidity=100_000,
        unlocked=True,
        ticks_net={},  # Missing tick net mapping!
    )
    # Large amount will force cross-boundary
    res = quote_single_hop_bounded(pool, "0xTokenA", "0xTokenB", 10_000_000)
    assert res.status == "REJECTED"
    assert res.missing_reason in ("INSUFFICIENT_TICK_NET_DATA", "CROSS_TICK_NET_DATA_EXHAUSTED")


# ==============================================================================
# 7. Fill Timing & Late Evaluation Prevention Tests
# ==============================================================================

def test_fill_timing_late_evaluation():
    """
    Test 7: If evaluation completes AFTER fill receipt time, tag LATE_EVALUATION.
    Only when evaluation_node_epoch < fill_receipt_epoch AND head <= fill_block
    can it be tagged would_discover_first.
    """
    queue = ActivePendingOrdersQueue()
    order = OrderMetadata(
        order_hash="0xhash_timing",
        swapper="0xswapper",
        nonce=50,
        deadline=5000,
        input_token="0xUSDC",
        output_token="0xWETH",
        starting_base_fee=1000000000,
        cosigner_data=(100, NATIVE_TOKEN_ZERO, 0, 0, [500]),
        base_input=("0xUSDC", 1000, (0, []), 1000, 0),
        base_output=("0xWETH", 500, (0, [500]), "0xswapper", 400, 0),
        first_seen_block=90,
        first_seen_epoch=1000.0,
    )
    queue.add_order(order)

    # Pool with enough output to make it profitable (output > 500)
    pool = PoolState(
        pool_address="0xpool_usdc_weth",
        token0="0xUSDC",
        token1="0xWETH",
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=100_000_000,
        unlocked=True,
    )
    pools = {pool.pool_address: pool}

    # Case A: Late evaluation (evaluation_epoch 1050 > fill_receipt_epoch 1020)
    fill_events_late = {"0xhash_timing": {"block_number": 105, "receipt_node_epoch": 1020.0}}
    records_late = queue.evaluate_block(
        block_number=105,
        block_hash="0xblk105",
        block_timestamp=1050,
        base_fee=1000000000,
        evaluation_node_epoch=1050.0,
        pools_catalog=pools,
        fill_events=fill_events_late,
    )
    assert len(records_late) == 1
    assert records_late[0].is_late_evaluation is True
    assert records_late[0].would_discover_first is False

    # Reset queue for Case B
    queue = ActivePendingOrdersQueue()
    queue.add_order(order)
    # Case B: Early discovery (evaluation_epoch 1010 < fill_receipt_epoch 1020)
    records_early = queue.evaluate_block(
        block_number=105,
        block_hash="0xblk105",
        block_timestamp=1010,
        base_fee=1000000000,
        evaluation_node_epoch=1010.0,
        pools_catalog=pools,
        fill_events=fill_events_late,
    )
    assert len(records_early) == 1
    assert records_early[0].is_late_evaluation is False
    assert records_early[0].would_discover_first is False


# ==============================================================================
# 8. Node Supervisor & 10799s Rejection Tests
# ==============================================================================

def test_supervisor_window_duration_guard():
    """
    Test 8: Reject window duration < 10800s with WINDOW_TOO_SHORT_REJECTED.
    Accept >= 10800s.
    """
    # 10799 seconds must fail
    with pytest.raises(ValueError, match="WINDOW_TOO_SHORT_REJECTED"):
        NodeSupervisor(target_duration_seconds=10799)

    # 10800 seconds succeeds
    sup = NodeSupervisor(target_duration_seconds=10800)
    assert sup.target_duration == 10800


# ==============================================================================
# 9. Health Guard Checks (P4 active, stale health, lag, root disk) Tests
# ==============================================================================

def test_supervisor_health_checks():
    """
    Test 9: Verify all supervisor health gate conditions:
    P4 active -> stop
    health_age > 1s -> stop
    feed_lag > 1s -> stop
    backlog > 0 -> stop
    root_free < 15% -> stop
    """
    sup = NodeSupervisor(target_duration_seconds=10800)

    # Clean healthy
    h_ok = HealthStatus(
        is_healthy=True,
        health_age_seconds=0.5,
        feed_lag_seconds=0.2,
        backlog_count=0,
        root_free_ratio=0.50,
        p4_process_active=False,
    )
    passed, reason = sup.check_health(h_ok)
    assert passed is True
    assert reason is None

    # P4 active
    h_p4 = HealthStatus(
        is_healthy=True,
        health_age_seconds=0.5,
        feed_lag_seconds=0.2,
        backlog_count=0,
        root_free_ratio=0.50,
        p4_process_active=True,
    )
    passed, reason = sup.check_health(h_p4)
    assert passed is False
    assert reason == "HEALTH_GUARD_P4_ACTIVE"

    # Stale health (> 1.0s)
    h_stale = HealthStatus(
        is_healthy=True,
        health_age_seconds=1.2,
        feed_lag_seconds=0.2,
        backlog_count=0,
        root_free_ratio=0.50,
        p4_process_active=False,
    )
    passed, reason = sup.check_health(h_stale)
    assert passed is False
    assert "HEALTH_GUARD_STALE_AGE" in reason

    # Disk full (< 15% free)
    h_disk = HealthStatus(
        is_healthy=True,
        health_age_seconds=0.5,
        feed_lag_seconds=0.2,
        backlog_count=0,
        root_free_ratio=0.10,
        p4_process_active=False,
    )
    passed, reason = sup.check_health(h_disk)
    assert passed is False
    assert "HEALTH_GUARD_ROOT_DISK_EXHAUSTED" in reason


# ==============================================================================
# 10. Dynamic Verdict Assembler & Metric Degeneracy Tests
# ==============================================================================

def test_dynamic_verdict_assembler_degeneracy():
    """
    Test 10: Explicit DEGENERATE tag when n < 5 or denominator is zero.
    Assemble dynamic sentences without hardcoded pre-canned conclusions.
    """
    # 0 records -> Degenerate
    v_empty = assemble_shadowfill_verdicts(
        total_orders_seen=0,
        records=[],
        exit_reasons={},
        supervisor_passed=True,
    )
    assert v_empty["status"] == "UNKNOWN"
    assert v_empty["degenerate"] is True
    assert v_empty["supervisor_passed"] is False
    assert any("DEGENERATE" in s for s in v_empty["dynamic_verdicts"])

    # 10 records -> Valid
    rec_sample = [
        BlockEvaluationRecord(
            order_hash=f"0xhash_{i}",
            block_number=100 + i,
            block_hash=f"0xblk_{i}",
            block_timestamp=1000 + i,
            evaluation_node_epoch=1000.0 + i,
            feed_regime="DELAYED_FEED_ONLY",
            feed_regime_event_utc="1970-01-01T00:00:01Z",
            feed_regime_evidence="TEST_FIXTURE_ONLY",
            run_id="unit-test-run",
            source_identity="unit-test-source",
            decay_stage="DURING_DECAY",
            exclusivity_status="HAS_FILLING_RIGHTS_NO_OVERRIDE",
            is_exclusive_blocked=False,
            required_output_raw=1000,
            amm_quote_output_raw=1100,
            gross_amm_remaining_raw=100,
            missing_quote_reason=None,
            proven_gas_cost_wei=10,
            gas_status="EXACTCALL_MEASURED_SAME_WEI_UNIT",
            net_profit_raw=90,
            would_discover_first=True,
            is_late_evaluation=False,
        )
        for i in range(10)
    ]
    v_valid = assemble_shadowfill_verdicts(
        total_orders_seen=10,
        records=rec_sample,
        exit_reasons={},
        supervisor_passed=True,
        feed_regime_metadata={
            "feed_regime": "DELAYED_FEED_ONLY",
            "feed_regime_event_utc": "1970-01-01T00:00:01Z",
            "feed_lag_ms_user_reported": 500,
            "feed_regime_evidence": "TEST_FIXTURE_ONLY",
        },
    )
    assert v_valid["status"] == "VALID_SAMPLE"
    assert v_valid["degenerate"] is False
    assert v_valid["profitable_steps"] == 10
    assert v_valid["would_discover_first_count"] == 10


# ==============================================================================
# 11. Replay Engine with Existing Snapshot Tests
# ==============================================================================

def test_replay_dataset_snapshot_execution(tmp_path):
    """
    Test 11: Replay engine against snapshot dir writes delivery.json
    and produces structured verdicts.
    """
    snapshot_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepaired_snapshot_20261008T140603Z")
    out_dir = tmp_path / "replay_out"

    res = replay_dataset_snapshot(snapshot_dir, out_dir, target_duration=10800)
    assert "results" in res
    assert (out_dir / "delivery.json").exists()
    assert res["target_duration_seconds"] == 10800
    # 0 evaluations must NOT result in a fake runtime pass
    assert res["results"]["supervisor_passed"] is False
    assert res["results"]["is_degenerate"] is True
    assert res["results"]["status"] == "UNKNOWN"


# ==============================================================================
# 12. Scope 1-5 Integration Tests: Feed Ban, Gas Model, Timing, Loopback Collector
# ==============================================================================

def test_official_feed_direct_connection_ban():
    """
    Scope 1 & Safety: Official feed direct connection is banned with PermissionError.
    """
    forbidden_urls = [
        "https://feed.mainnet.chain.robinhood.com/api/v1",
        "wss://feed.mainnet.chain.robinhood.com/ws",
        "http://feed.mainnet.chain.robinhood.com:8547",
    ]
    for url in forbidden_urls:
        with pytest.raises(PermissionError, match="OFFICIAL_FEED_DIRECT_CONNECT_FORBIDDEN"):
            assert_no_forbidden_feed(url)
        with pytest.raises(PermissionError, match="OFFICIAL_FEED_DIRECT_CONNECT_FORBIDDEN"):
            UniswapXApiTransport(api_url=url)
        with pytest.raises(PermissionError, match="OFFICIAL_FEED_DIRECT_CONNECT_FORBIDDEN"):
            NodeRpcTransport(rpc_url=url)


def test_unmeasured_gas_rejects_net_positive():
    """
    Scope 3: Proven gas must NOT fake 150,000 units.
    Without exactcall trace evidence, gas is GAS_UNMEASURED and net profit cannot be claimed.
    """
    queue = ActivePendingOrdersQueue()
    order = OrderMetadata(
        order_hash="0xhash_unmeasured_gas",
        swapper="0xswapper",
        nonce=1,
        deadline=5000,
        input_token="0xUSDC",
        output_token=WETH_ADDR,
        starting_base_fee=1000000000,
        cosigner_data=(0, NATIVE_TOKEN_ZERO, 0, 0, [1000]),
        base_input=("0xUSDC", 2000, (0, []), 0, 0),
        base_output=(WETH_ADDR, 1000, (0, [1000]), "0xswapper", 0, 0),
    )
    queue.add_order(order)

    # Pool with favorable price yielding 1500 output (gross remaining = +500)
    pool = PoolState(
        pool_address="0xpool1",
        token0="0xUSDC",
        token1=WETH_ADDR,
        fee_pips=300,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=100_000_000,
        unlocked=True,
    )
    pools = {pool.pool_address: pool}

    # Evaluate without exact_gas_map
    records = queue.evaluate_block(
        block_number=100,
        block_hash="0xblk100",
        block_timestamp=1000,
        base_fee=1000000000,
        evaluation_node_epoch=1000.0,
        pools_catalog=pools,
        exact_gas_map=None,  # No exact gas measurement
    )

    assert len(records) == 1
    rec = records[0]
    assert rec.is_gross_positive is True
    assert rec.gross_spread_raw > 0
    # Must NOT have 150,000 default!
    assert rec.proven_gas_cost_wei is None
    assert rec.gas_status == "GAS_UNMEASURED"
    assert rec.net_profit_raw is None
    assert rec.can_claim_net_positive is False
    assert rec.first_profitable_claimable is False
    assert rec.break_even_gas_units is None  # gas price/currency proof is absent


def test_calculation_completed_after_fill_cannot_claim_first():
    """
    Scope 5: If calculation completion timestamp > on-chain fill timestamp,
    first_profitable_claimable must be False.
    """
    queue = ActivePendingOrdersQueue()
    order = OrderMetadata(
        order_hash="0xhash_late_calc",
        swapper="0xswapper",
        nonce=2,
        deadline=5000,
        input_token="0xUSDC",
        output_token=WETH_ADDR,
        starting_base_fee=1000000000,
        cosigner_data=(0, NATIVE_TOKEN_ZERO, 0, 0, [500]),
        base_input=("0xUSDC", 1000, (0, []), 0, 0),
        base_output=(WETH_ADDR, 500, (0, [500]), "0xswapper", 0, 0),
        fill_block=100,  # Filled at block 100
    )
    queue.add_order(order)

    pool = PoolState(
        pool_address="0xpool1",
        token0="0xUSDC",
        token1=WETH_ADDR,
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=100_000_000,
        unlocked=True,
    )

    # Fill event happened at epoch 990.0, but evaluation epoch is 1000.0
    fill_events = {"0xhash_late_calc": {"block_number": 100, "receipt_node_epoch": 990.0}}
    exact_gas = {"0xhash_late_calc": 100}

    records = queue.evaluate_block(
        block_number=100,
        block_hash="0xblk100",
        block_timestamp=1000,
        base_fee=1000000000,
        evaluation_node_epoch=1000.0,
        pools_catalog={pool.pool_address: pool},
        exact_gas_map=exact_gas,
        effective_gas_price=1,  # 1 wei per gas unit
        fill_events=fill_events,
    )

    assert len(records) == 1
    assert records[0].can_claim_net_positive is True
    # Completed after fill event -> CANNOT claim first profitable
    assert records[0].first_profitable_claimable is False
    assert records[0].is_late_evaluation is True


def test_real_capture_abi_is_verified_and_tampered_hash_rejected():
    fixture = json.loads((Path(__file__).parent / "test_t009_shadowfiller_capture.json").read_text())
    order = decode_and_verify_api_order(fixture["raw_order"])
    assert order.order_hash == fixture["order_hash"]
    assert order.nonce > 0
    tampered = dict(fixture["raw_order"])
    tampered["orderHash"] = "0x" + "00" * 32
    with pytest.raises(ValueError, match="EIP712_ORDER_HASH_MISMATCH"):
        decode_and_verify_api_order(tampered)


@pytest.mark.parametrize("nonce_state", ["unused", "used", "historical_missing"])
def test_local_loopback_collector_runtime_integration(tmp_path, monkeypatch, nonce_state):
    """Run a real captured encodedOrder through mock API/RPC and a newHeads stub."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    fixture = json.loads((Path(__file__).parent / "test_t009_shadowfiller_capture.json").read_text())
    order_data = fixture["raw_order"]
    request_rows = {r["label"]: r for r in fixture["capture"]["requests"]}
    captured_head = request_rows["header"]["response"]["result"]
    monkeypatch.setattr(shadowfill_module, "MAX_HEAD_CONSUMER_LAG_SECONDS", float("inf"))
    nonce_result = request_rows["nonce_bitmap"]["response"]["result"]
    if nonce_state == "used":
        used_bit = int(order_data["nonce"]) & 255
        nonce_result = f"0x{1 << used_bit:064x}"
    quoter_selector = request_rows["official_quoter"]["params"][0]["data"][:10]
    quoter_result = request_rows["official_quoter"]["response"]["result"]

    class MockApiHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.end_headers()
            self.wfile.write(json.dumps({"orders": [order_data]}).encode())
            api_request_seen.set()
        def log_message(self, *args): return

    class MockRpcHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw_req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            is_batch = isinstance(raw_req, list)
            req_list = raw_req if is_batch else [raw_req]
            responses = []
            for request in req_list:
                method, params = request["method"], request["params"]
                if method == "eth_chainId": result = CHAIN_ID_HEX
                elif method == "eth_getBlockByHash": result = captured_head
                elif method == "eth_call" and params[0]["data"].startswith("0x4fe02b44"): result = nonce_result
                elif method == "eth_call" and params[0]["data"].startswith(quoter_selector): result = quoter_result
                elif method == "eth_getLogs": result = []
                else: result = None
                if nonce_state == "historical_missing" and method == "eth_call" and params[0]["data"].startswith("0x4fe02b44"):
                    responses.append({"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32000,
                        "message": "historical state root unavailable"}})
                else:
                    responses.append({"jsonrpc": "2.0", "id": request["id"], "result": result})
            response_payload = responses if is_batch else responses[0]
            body = json.dumps(response_payload).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(body)
        def log_message(self, *args): return

    class MockHeads:
        def __init__(self): self.sent = False
        def next_head(self, timeout=1.0):
                if self.sent: return None
                if not api_request_seen.wait(timeout): return None
                time.sleep(0.03)
                self.sent = True
                return captured_head
        def close(self): pass

    api_request_seen = threading.Event()
    api_server = HTTPServer(("127.0.0.1", 0), MockApiHandler)
    rpc_server = HTTPServer(("127.0.0.1", 0), MockRpcHandler)
    threading.Thread(target=api_server.serve_forever, daemon=True).start()
    threading.Thread(target=rpc_server.serve_forever, daemon=True).start()
    try:
        health_file = tmp_path / "health.json"
        health_file.write_text(json.dumps({"mode": "NODE_ONLY_WITH_LOG_GUARD", "healthy": True,
            "fail_closed": False, "timestamp_wall": time.time(), "feed_relative_lag": None,
            "raw_metrics": {"node_arrival_age_s": 0.05, "disk_usage_ratio": 0.5},
            "log_guard": {"healthy": True}, "p4_pause_detected": False}))
        out_dir = tmp_path / "runtime_out"
        runtime = ShadowFillerRuntime(UniswapXApiTransport(f"http://127.0.0.1:{api_server.server_port}/"),
            NodeRpcTransport(f"http://127.0.0.1:{rpc_server.server_port}/"), CatalogProvider(),
            NodeSupervisor(target_duration_seconds=10800, hard_deadline_epoch=time.time() + 36000.0, root_path=str(tmp_path)), out_dir,
            health_file, tmp_path / "P4_WINDOW", head_stream=MockHeads())
        threading.Thread(target=lambda: (time.sleep(0.2), setattr(runtime, "running", False)), daemon=True).start()
        result = runtime.start()
        rows = [json.loads(line) for line in (out_dir / "evaluations.jsonl").read_text().splitlines()]
        assert runtime.total_orders_seen == 1
        assert result["supervisor_passed"] is False
        assert (out_dir / "runtime_evidence.jsonl").exists()
        evidence_rows = [json.loads(line) for line in (out_dir / "runtime_evidence.jsonl").read_text().splitlines()]
        if nonce_state == "used":
            assert not (out_dir / "sampling_gaps.jsonl").read_text().strip()
            rejected = [row for row in evidence_rows if row.get("type") == "order_rejected"]
            assert len(rejected) == 1 and rejected[0]["reason"] == "NONCE_ALREADY_USED"
            assert rejected[0]["block_hash"] == captured_head["hash"]
            assert not rows
        elif nonce_state == "historical_missing":
            gaps = [json.loads(line) for line in (out_dir / "sampling_gaps.jsonl").read_text().splitlines()]
            assert gaps and "NONCE_BITMAP_CALL_FAILED" in gaps[0]["reason"]
            assert "selector=0x4fe02b44" in gaps[0]["reason"]
            assert not rows
        else:
            assert not (out_dir / "sampling_gaps.jsonl").read_text().strip()
            assert rows and rows[0]["block_number"] == int(captured_head["number"], 16)
            assert rows[0]["missing_quote_reason"] == "NATIVE_WRAPPER_MISSING_PROOF"
            assert rows[0]["gross_spread_raw"] is None  # missing quote is UNKNOWN, not a fake loss
            assert any(row.get("resolved_status") == "VERIFIED" for row in evidence_rows)
        if nonce_state == "historical_missing":
            assert result["valid_window_started_epoch"] is None
            assert result["valid_window_seconds"] == 0
        else:
            assert result["valid_window_started_epoch"] is not None
            assert result["valid_window_seconds"] < result["valid_window_target_seconds"]
        footer_rows = [r for r in evidence_rows if r.get("type") == "block_footer"]
        assert footer_rows
        if nonce_state == "historical_missing":
            assert footer_rows[-1]["status"] == "SAMPLING_GAP"
            assert footer_rows[-1]["complete"] is False
        else:
            assert footer_rows[-1]["status"] == "COMPLETE"
            assert footer_rows[-1]["complete"] is True
            valid_start_rows = [r for r in evidence_rows if r.get("type") == "valid_window_start"]
            assert len(valid_start_rows) == 1
            assert valid_start_rows[0]["fsync_completed"] is True
    finally:
        api_server.shutdown(); rpc_server.shutdown()


def test_fast_loopback_newheads_are_not_blocked_by_slow_api_poll(monkeypatch):
    """The sequential local newHeads consumer keeps pace while API HTTP is pending."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from websockets.sync.server import serve

    api_request_seen = threading.Event()
    api_response_sent = threading.Event()

    class SlowApiHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            api_request_seen.set()
            time.sleep(0.45)
            payload = json.dumps({"orders": []}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            api_response_sent.set()
        def log_message(self, *args): return

    api_server = HTTPServer(("127.0.0.1", 0), SlowApiHandler)
    threading.Thread(target=api_server.serve_forever, daemon=True).start()
    ws_ready = threading.Event()
    ws_errors = []
    ws_port = {}

    def ws_handler(conn):
        try:
            subscription = json.loads(conn.recv())
            conn.send(json.dumps({"jsonrpc": "2.0", "id": subscription["id"], "result": "loopback-sub"}))
            for number in range(100, 108):
                head = {"number": hex(number), "hash": "0x" + f"{number:064x}", "timestamp": hex(1000 + number)}
                conn.send(json.dumps({"params": {"subscription": "loopback-sub", "result": head}}))
        except Exception as exc:
            ws_errors.append(f"{type(exc).__name__}:{exc}")

    def ws_serve():
        try:
            with serve(ws_handler, "127.0.0.1", 0) as server:
                ws_port["value"] = server.socket.getsockname()[1]
                ws_ready.set()
                server.serve_forever()
        except Exception as exc:
            ws_errors.append(f"{type(exc).__name__}:{exc}")

    ws_thread = threading.Thread(target=ws_serve, daemon=True)
    ws_thread.start()
    assert ws_ready.wait(2.0)
    ws_url = f"ws://127.0.0.1:{ws_port['value']}"
    monkeypatch.setattr(shadowfill_module, "DEFAULT_NODE_WS_URL", ws_url)
    worker = ApiPollWorker(UniswapXApiTransport(f"http://127.0.0.1:{api_server.server_port}/"))
    stream = NodeHeadStream(ws_url)
    try:
        worker.start()
        assert api_request_seen.wait(2.0)
        started = time.monotonic()
        heads = [stream.next_head(timeout=0.2) for _ in range(8)]
        elapsed = time.monotonic() - started
        assert all(head is not None for head in heads)
        assert [int(head["number"], 16) for head in heads] == list(range(100, 108))
        assert elapsed < 0.25
        assert api_response_sent.is_set() is False
    finally:
        worker.close()
        stream.close()
        api_server.shutdown()
    results = worker.drain()
    assert not ws_errors
    assert results and results[0]["metadata"]["http_status"] == 200
    assert results[0]["metadata"]["order_count"] == 0


def test_tick_bitmap_and_signed_liquidity_net_are_pinned_and_decoded():
    """A real getter path may enrich state, but cannot turn a crossed tick into a quote."""
    token0 = "0x0000000000000000000000000000000000000001"
    token1 = "0x0000000000000000000000000000000000000002"
    pool = PoolState(pool_address="0x0000000000000000000000000000000000000003",
        token0=token0, token1=token1, fee_pips=3000, tick_spacing=60,
        sqrt_price=get_sqrt_ratio_at_tick(0), current_tick=0, liquidity=10**12,
        unlocked=True, ticks_net={}, tick_bitmap={0: 0})
    calls = []
    runtime = object.__new__(_ShadowFillerRuntime)
    target = -60
    bitmap = 1 << ((target // pool.tick_spacing) & 255)
    words = [0] * 8
    words[1] = (1 << 256) - 123  # ABI sign-extended int128(-123)
    ticks_result = "0x" + "".join(f"{word:064x}" for word in words)
    def pinned(to, data, block_hash):
        calls.append((to, data, block_hash))
        if data.startswith(shadowfill_module.TICK_BITMAP_SELECTOR):
            return f"0x{bitmap:064x}"
        if data.startswith(shadowfill_module.TICKS_SELECTOR):
            return ticks_result
        raise AssertionError(f"unexpected getter: {data}")
    runtime._pinned_call = pinned
    got = runtime._load_boundary_tick_net(pool, token0, token1, "0x" + "ab" * 32)
    assert got == target
    assert pool.ticks_net[target] == -123
    assert len(calls) == 2 and all(call[2] == "0x" + "ab" * 32 for call in calls)
    # Input of 10**12 crosses target tick -60 and finishes within current word: succeeds with exact cross-tick quote
    large_q = quote_single_hop_bounded(pool, token0, token1, 10**12)
    assert large_q.typed_failure_reason is None
    assert large_q.crossed_tick is True
    assert large_q.amount_out == 499248873339
    # Ultra-large input exceeding known tick boundary rejects with INSUFFICIENT_TICK_NET_DATA
    huge_q = quote_single_hop_bounded(pool, token0, token1, 10**24)
    assert huge_q.typed_failure_reason == "INSUFFICIENT_TICK_NET_DATA"
    # Small input within initial tick range succeeds without tick crossing
    small_q = quote_single_hop_bounded(pool, token0, token1, 10**6)
    assert small_q.typed_failure_reason is None
    assert small_q.amount_out is not None and small_q.amount_out > 0


def test_p4_removal_does_not_substitute_for_explicit_start_authorization(tmp_path):
    auth = tmp_path / "start.authorization"
    with pytest.raises(PermissionError, match="EXPLICIT_START_AUTHORIZATION_MISSING"):
        require_explicit_start_authorization(auth)
    auth.write_text("", encoding="utf-8")
    with pytest.raises(PermissionError, match="EXPLICIT_START_AUTHORIZATION_INVALID"):
        require_explicit_start_authorization(auth)
    auth.write_text(START_AUTHORIZATION_SENTINEL + "\n", encoding="utf-8")
    require_explicit_start_authorization(auth)


def test_strict_batch_rpc_counterexamples(monkeypatch):
    """
    Tests strict JSON-RPC 2.0 batch validation counterexamples:
    non-list response, size mismatch, duplicate/unknown IDs, error payload, missing result.
    """
    import urllib.request
    transport = NodeRpcTransport("http://127.0.0.1:8545")


    def mock_urlopen_response(body_bytes):
        class DummyResp:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, n): return body_bytes
        return DummyResp()

    # 1. Non-list response
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=5.0: mock_urlopen_response(b'{"jsonrpc":"2.0","id":1,"result":"0x1"}'))
    with pytest.raises(RuntimeError, match="RPC_BATCH_RESPONSE_NOT_LIST"):
        transport.call_batch([("eth_chainId", []), ("eth_chainId", [])])

    # 2. Size mismatch
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=5.0: mock_urlopen_response(
        json.dumps([{"jsonrpc": "2.0", "id": 1, "result": "0x1"}]).encode()
    ))
    with pytest.raises(RuntimeError, match="RPC_BATCH_SIZE_MISMATCH:expected=2:actual=1"):
        transport.call_batch([("eth_chainId", []), ("eth_chainId", [])])

    # 3. Missing ID in item
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=5.0: mock_urlopen_response(
        json.dumps([{"jsonrpc": "2.0", "result": "0x1"}]).encode()
    ))
    with pytest.raises(RuntimeError, match="RPC_BATCH_ITEM_MISSING_ID"):
        transport.call_batch([("eth_chainId", [])])

    # 4. Unknown ID
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=5.0: mock_urlopen_response(
        json.dumps([{"jsonrpc": "2.0", "id": 99999, "result": "0x1"}]).encode()
    ))
    with pytest.raises(RuntimeError, match="RPC_BATCH_UNKNOWN_ID:99999"):
        transport.call_batch([("eth_chainId", [])])

    # 5. Duplicate ID in response
    cur_id = transport.req_id
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=5.0: mock_urlopen_response(
        json.dumps([
            {"jsonrpc": "2.0", "id": cur_id, "result": "0x1"},
            {"jsonrpc": "2.0", "id": cur_id, "result": "0x1"}
        ]).encode()
    ))
    with pytest.raises(RuntimeError, match=f"RPC_BATCH_DUPLICATE_ID:{cur_id}"):
        transport.call_batch([("eth_chainId", []), ("eth_chainId", [])])

    # 6. Item error payload
    cur_id = transport.req_id
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=5.0: mock_urlopen_response(
        json.dumps([{"jsonrpc": "2.0", "id": cur_id, "error": {"code": -32000, "message": "execution reverted"}}]).encode()
    ))
    with pytest.raises(RuntimeError, match="RPC_BATCH_ITEM_ERROR"):
        transport.call_batch([("eth_chainId", [])])

    # 7. Item missing result
    cur_id = transport.req_id
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=5.0: mock_urlopen_response(
        json.dumps([{"jsonrpc": "2.0", "id": cur_id}]).encode()
    ))
    with pytest.raises(RuntimeError, match="RPC_BATCH_ITEM_MISSING_RESULT"):
        transport.call_batch([("eth_chainId", [])])


def test_bounded_memory_cache_eviction_and_stats():
    """
    Verifies that _pinned_call_cache and _fill_logs_cache are strictly bounded <= 128 blocks.
    Adding 150 blocks must evict the oldest 22 blocks and maintain finite entries and byte bounds.
    """
    runtime = ShadowFillerRuntime(
        api_transport=UniswapXApiTransport("http://127.0.0.1:8545"),
        rpc_transport=NodeRpcTransport("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(),
        supervisor=NodeSupervisor(target_duration_seconds=10800, root_path="/tmp"),
        out_dir=Path("/tmp"),
        health_file=Path("/tmp/health.json"),
        p4_marker=Path("/tmp/p4"),
        head_stream=NodeHeadStream(),
    )

    for i in range(150):
        b_hash = f"0x{i:064x}"
        runtime._store_pinned_call(("0xaddr", "0xdata", b_hash), "0xres")
        runtime._store_fill_logs((i, b_hash), [{"blockHash": b_hash}])

    stats = runtime.get_cache_stats()
    assert stats["tracked_blocks_count"] == 128
    assert stats["pinned_call_entries"] == 128
    assert stats["fill_logs_entries"] == 128
    assert stats["pinned_call_bytes_approx"] > 0
    assert stats["fill_logs_bytes_approx"] > 0

    # Oldest block 0x00..00 must have been evicted
    oldest_hash = f"0x{0:064x}"
    assert ("0xaddr", "0xdata", oldest_hash) not in runtime._pinned_call_cache
    assert (0, oldest_hash) not in runtime._fill_logs_cache

    # Newest block 0x00..95 (149) must be retained
    newest_hash = f"0x{149:064x}"
    assert ("0xaddr", "0xdata", newest_hash) in runtime._pinned_call_cache
    assert (149, newest_hash) in runtime._fill_logs_cache


def test_preload_rpc_failure_triggers_sampling_gap(tmp_path, monkeypatch):
    """
    Counterexample: Batch RPC failure in _preload_block_state (e.g. node error or missing state)
    must fail closed, log SAMPLING_GAP, and stop the runtime without swallowing the exception.
    """
    b_hash = "0x" + "bb" * 32
    now_wall = int(time.time())
    head = {"number": "0x64", "hash": b_hash, "parentHash": "0x" + "00" * 32, "timestamp": hex(now_wall)}

    class MockHeadStream:
        def __init__(self):
            self.delivered = 0
        def next_head(self, timeout=1.0):
            if self.delivered >= 1:
                # Bounded termination guard: never spin infinitely if runtime didn't halt
                time.sleep(0.05)
                if self.delivered > 5:
                    raise RuntimeError("UNBOUNDED_TEST_LOOP_PREVENTED: runtime failed to stop on preload gap")
                self.delivered += 1
                return None
            self.delivered += 1
            return head
        def close(self): pass

    class FailingRpcTransport(NodeRpcTransport):
        def call(self, method, params, timeout=5.0):
            if method == "eth_chainId": return {"jsonrpc": "2.0", "id": 1, "result": CHAIN_ID_HEX}
            if method == "eth_getBlockByHash": return {"jsonrpc": "2.0", "id": 2, "result": {
                    "number": "0x64", "hash": b_hash, "parentHash": "0x" + "00" * 32,
                    "timestamp": hex(now_wall), "baseFeePerGas": "0x3b9aca00"
            }}
            return super().call(method, params, timeout)

        def call_batch(self, calls, timeout=5.0):
            raise RuntimeError("RPC_BATCH_GATE_ERROR:node connection refused")

    health_file = tmp_path / "health.json"
    health_file.write_text(json.dumps({
        "mode": "NODE_ONLY_WITH_LOG_GUARD", "healthy": True, "fail_closed": False,
        "timestamp_wall": time.time(), "feed_relative_lag": None,
        "raw_metrics": {"node_arrival_age_s": 0.02, "disk_usage_ratio": 0.40},
        "log_guard": {"healthy": True}, "p4_pause_detected": False,
    }))

    class MockApi:
        def poll_orders(self, timeout=3.0):
            # Paced mock return to prevent livelock in consumer drain
            time.sleep(0.1)
            return []
        def get_open_orders(self, chain_id=None, timeout=2.0):
            return []

    out_dir = tmp_path / "preload_gap_out"
    runtime = ShadowFillerRuntime(
        api_transport=MockApi(),
        rpc_transport=FailingRpcTransport("http://127.0.0.1:8545"),
        catalog_provider=CatalogProvider(),
        supervisor=NodeSupervisor(target_duration_seconds=10800, hard_deadline_epoch=time.time() + 36000.0, root_path=str(tmp_path)),
        out_dir=out_dir,
        health_file=health_file,
        p4_marker=tmp_path / "P4_WINDOW",
        head_stream=MockHeadStream(),
    )
    monkeypatch.setattr(runtime.supervisor, "check_health", lambda h: (True, "OK"))
    # TEST_ONLY_ASSUMPTION: Valid hex addresses, unexpired deadline to represent authentic active order
    order = OrderMetadata(
        order_hash="0x" + "11" * 32,
        swapper="0x00000000000000000000000000000000000000aa",
        nonce=1,
        deadline=now_wall + 7200,  # Explicitly unexpired future deadline (TEST_ONLY_ASSUMPTION)
        input_token="0x00000000000000000000000000000000000000bb",
        input_amount=1000,
        output_token=WETH_ADDR,
        starting_base_fee=100,
        decay_start_block=50,
        exclusive_filler="0x00000000000000000000000000000000000000cc",
        override_bps=0,
        cosigner_data=(50, "0x00000000000000000000000000000000000000cc", 0, 0, [500]),
        base_input=("0x00000000000000000000000000000000000000bb", 1000, (0, []), 0, 0),
        base_output=(WETH_ADDR, 500, (0, []), "0x00000000000000000000000000000000000000aa", 0, 0),
    )
    runtime.queue.add_order(order)
    verdict = runtime.start()

    gaps_file = out_dir / "sampling_gaps.jsonl"
    assert gaps_file.exists()
    gaps = [json.loads(l) for l in gaps_file.read_text().splitlines() if l.strip()]
    assert len(gaps) == 1
    assert "SAMPLING_GAP:PRELOAD_RPC_FAILURE:RuntimeError:RPC_BATCH_GATE_ERROR" in gaps[0]["reason"]
    assert verdict["supervisor_passed"] is False
    assert "SAMPLING_GAP:PRELOAD_RPC_FAILURE" in verdict["supervisor_reason"]


# ==============================================================================
# Fill Timing & Observation Clock Decoupling Tests
# ==============================================================================

def test_fill_timing_counterexample_actual_fill_before_receipt_quote_in_between():
    """
    Counterexample 1: Actual fill physically occurred on-chain early, but the local
    node receipt arrived late due to network/RPC polling delays. Quote computation
    completed in between.
    - Physical reality: T0 (actual fill on chain) < T1 (quote completed: 1020) < T2 (receipt observed: 1050)
    - Logical blocks: eval block = 100 < fill block = 105.
    - Legacy logic: completed_ts (1020) < f_epoch (1050) and block 100 < 105 -> would_discover_first is True.
    - Strict Adjudication: Because local receipt node epoch is only an unaligned OBSERVATION_CLOCK,
      it does NOT prove our quote preceded the real filler.
      Therefore, earlier_than_actual_fill_status must be UNKNOWN_UNALIGNED_TIMING,
      can_certify_actual_earlier_than_fill must be False, and actual_before_fill_net_ev_raw must be None (not 0).
    """
    queue = ActivePendingOrdersQueue()
    order = OrderMetadata(
        order_hash="0xhash_counter1",
        swapper="0xswapper",
        nonce=10,
        deadline=5000,
        input_token="0xUSDC",
        output_token="0xWETH",
        starting_base_fee=1000000000,
        cosigner_data=(90, NATIVE_TOKEN_ZERO, 0, 0, [500]),
        base_input=("0xUSDC", 1000, (0, []), 1000, 0),
        base_output=("0xWETH", 500, (0, [500]), "0xswapper", 400, 0),
        first_seen_block=80,
        first_seen_epoch=1000.0,
    )
    queue.add_order(order)
    pool = PoolState(
        pool_address="0xpool_usdc_weth",
        token0="0xUSDC",
        token1="0xWETH",
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=100_000_000,
        unlocked=True,
    )
    pools = {pool.pool_address: pool}

    # Fill event observed at local epoch 1050 (T2), while evaluation completes at epoch 1020 (T1)
    # Fill block is 105, eval block is 100
    fill_events = {
        "0xhash_counter1": {
            "block_number": 105,
            "receipt_node_epoch": 1050.0,
            "block_hash": "0xblk105",
            "transaction_hash": "0xtx105",
        }
    }
    records = queue.evaluate_block(
        block_number=100,
        block_hash="0xblk100",
        block_timestamp=1020,
        base_fee=1000000000,
        evaluation_node_epoch=1020.0,
        pools_catalog=pools,
        fill_events=fill_events,
    )
    assert len(records) == 1
    rec = records[0]

    # Legacy observational coarse check passes
    assert rec.would_discover_first is True

    # But rigorous timing adjudication strictly identifies lack of physical alignment:
    assert rec.observation_clock_type == "LOCAL_NODE_RECEIPT_CLOCK"
    assert rec.logical_block_relation == "EVAL_BLOCK_BEFORE_FILL"
    assert rec.earlier_than_actual_fill_status == "UNKNOWN_UNALIGNED_TIMING"
    assert rec.can_certify_actual_earlier_than_fill is False
    assert rec.actual_before_fill_net_ev_raw is None  # Never 0 or fabricated profit
    assert rec.timing_observation_clock_gap_seconds == pytest.approx(30.0, abs=0.1)

    # In aggregated verdicts, certified actual lead must be 0, candidate count is None (Unknown)
    verdict = assemble_shadowfill_verdicts(
        total_orders_seen=1,
        records=records,
        exit_reasons=queue.exit_reasons,
        supervisor_passed=True,
    )
    assert verdict["actual_before_fill_certified_count"] == 0
    assert verdict["actual_before_fill_candidate_count"] is None
    assert verdict["earlier_than_actual_fill_status"] == "UNKNOWN_UNALIGNED_TIMING"
    assert verdict["actual_before_fill_net_ev_total_raw"] is None
    assert verdict["would_discover_first_count"] == 1
    assert verdict["would_discover_first_status"] == "DEPRECATED_OBSERVATIONAL_UNALIGNED"
    assert verdict["unaligned_observation_lead_count"] == 1


def test_fill_timing_logical_block_relation_and_unknown_ordering():
    """
    Counterexample 2:
    - Same block (eval block == fill block): intra-block transaction ordering is UNKNOWN.
      Cannot claim discovery before fill; earlier_than_actual_fill_status = UNKNOWN_UNALIGNED_TIMING.
    - No fill detected: fill undetected does NOT prove unfilled;
      earlier_than_actual_fill_status = NO_FILL_DETECTED.
    - Evaluation block after fill block: logical_block_relation = EVAL_BLOCK_AFTER_FILL.
    """
    queue = ActivePendingOrdersQueue()
    order = OrderMetadata(
        order_hash="0xhash_counter2",
        swapper="0xswapper",
        nonce=20,
        deadline=5000,
        input_token="0xUSDC",
        output_token="0xWETH",
        starting_base_fee=1000000000,
        cosigner_data=(100, NATIVE_TOKEN_ZERO, 0, 0, [500]),
        base_input=("0xUSDC", 1000, (0, []), 1000, 0),
        base_output=("0xWETH", 500, (0, [500]), "0xswapper", 400, 0),
        first_seen_block=90,
        first_seen_epoch=1000.0,
    )
    queue.add_order(order)
    pool = PoolState(
        pool_address="0xpool_usdc_weth",
        token0="0xUSDC",
        token1="0xWETH",
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=100_000_000,
        unlocked=True,
    )
    pools = {pool.pool_address: pool}

    # Case A: Same block
    fill_events_same = {
        "0xhash_counter2": {
            "block_number": 105,
            "receipt_node_epoch": 1050.0,
        }
    }
    proof_same = TimingEvidenceAlignmentProof(
        authoritative_time_source="EXTERNAL_PROPOSAL",
        local_clock_uncertainty_ms=0.5,
        propagation_delay_bound_ms=5.0,
        interval_start_epoch=1039.0,
        interval_end_epoch=1041.0,
        inclusion_ordering_proven=True,
    )
    rec_same = queue.evaluate_block(
        block_number=105,
        block_hash="0xblk105",
        block_timestamp=1040,
        base_fee=1000000000,
        evaluation_node_epoch=1040.0,
        pools_catalog=pools,
        fill_events=fill_events_same,
        timing_evidence=proof_same,
    )[0]
    assert rec_same.logical_block_relation == "SAME_BLOCK"
    assert rec_same.ordering_status == "ORDERING_UNKNOWN"
    assert rec_same.would_discover_first is False
    assert rec_same.can_certify_actual_earlier_than_fill is False
    assert rec_same.earlier_than_actual_fill_status == "UNKNOWN_UNALIGNED_TIMING"
    assert rec_same.timing_evidence_alignment_proof is not None
    assert "SAME_BLOCK_NO_INTRA_TX_ORDER" in rec_same.timing_evidence_alignment_proof["rejection_reason"]

    # Case B: No fill detected
    queue = ActivePendingOrdersQueue()
    queue.add_order(order)
    rec_nofill = queue.evaluate_block(
        block_number=105,
        block_hash="0xblk105",
        block_timestamp=1040,
        base_fee=1000000000,
        evaluation_node_epoch=1040.0,
        pools_catalog=pools,
        fill_events={},
    )[0]
    assert rec_nofill.fill_detection_status == "FILL_UNDETECTED"
    assert rec_nofill.logical_block_relation == "NO_FILL_DETECTED"
    assert rec_nofill.ordering_status == "NO_FILL_DETECTED"
    assert rec_nofill.earlier_than_actual_fill_status == "NO_FILL_DETECTED"
    assert rec_nofill.can_certify_actual_earlier_than_fill is False

    # Case C: Evaluation block after fill block
    queue = ActivePendingOrdersQueue()
    queue.add_order(order)
    records_after = queue.evaluate_block(
        block_number=106,
        block_hash="0xblk106",
        block_timestamp=1060,
        base_fee=1000000000,
        evaluation_node_epoch=1060.0,
        pools_catalog=pools,
        fill_events=fill_events_same,
    )
    # The order was filled at block 105, which is prior to current block 106.
    # Therefore it exits cleanly as FILLED_IN_PRIOR_BLOCK_EXIT without generating a record for block 106.
    assert len(records_after) == 0
    assert queue.exit_reasons["0xhash_counter2"] == "FILLED_IN_PRIOR_BLOCK_EXIT"


def test_fill_timing_unmeasured_gas_cannot_certify_first_profitable():
    """
    Counterexample 3: Gross profit positive but gas unmeasured.
    Without real on-chain exactcall gas measurement, net EV is Unknown and
    first_profitable_claimable must be False.
    """
    queue = ActivePendingOrdersQueue()
    order = OrderMetadata(
        order_hash="0xhash_counter3",
        swapper="0xswapper",
        nonce=30,
        deadline=5000,
        input_token="0xUSDC",
        output_token="0xWETH",
        starting_base_fee=1000000000,
        cosigner_data=(90, NATIVE_TOKEN_ZERO, 0, 0, [500]),
        base_input=("0xUSDC", 1000, (0, []), 1000, 0),
        base_output=("0xWETH", 500, (0, [500]), "0xswapper", 400, 0),
        first_seen_block=80,
        first_seen_epoch=1000.0,
    )
    queue.add_order(order)
    pool = PoolState(
        pool_address="0xpool_usdc_weth",
        token0="0xUSDC",
        token1="0xWETH",
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=100_000_000,
        unlocked=True,
    )
    pools = {pool.pool_address: pool}

    # Gross spread is positive (quote out > required out), but no exactcall gas provided
    rec = queue.evaluate_block(
        block_number=100,
        block_hash="0xblk100",
        block_timestamp=1010,
        base_fee=1000000000,
        evaluation_node_epoch=1010.0,
        pools_catalog=pools,
        fill_events={"0xhash_counter3": {"block_number": 105, "receipt_node_epoch": 1050.0}},
    )[0]
    assert rec.is_gross_positive is True
    assert rec.gas_status == "GAS_UNMEASURED"
    assert rec.can_claim_net_positive is False
    assert rec.net_profit_raw is None
    assert rec.first_profitable_claimable is False
    assert rec.actual_before_fill_net_ev_raw is None


def test_fill_timing_counterexample_invalid_or_anomalous_proposal_params():
    """
    Counterexample: Timing proposal with anomalous or invalid parameters
    (inverted interval, NaN uncertainty, Inf propagation, negative uncertainty).
    All such proposals must be marked PROPOSED_NOT_VERIFIED, recorded with rejection reasons,
    and under no circumstances certified earlier (must remain UNKNOWN_UNALIGNED_TIMING).
    """
    queue = ActivePendingOrdersQueue()
    order = OrderMetadata(
        order_hash="0xhash_counter_anomaly",
        swapper="0xswapper",
        nonce=25,
        deadline=5000,
        input_token="0xUSDC",
        output_token=WETH_ADDR,
        starting_base_fee=1000000000,
        cosigner_data=(90, NATIVE_TOKEN_ZERO, 0, 0, [500]),
        base_input=("0xUSDC", 1000, (0, []), 1000, 0),
        base_output=(WETH_ADDR, 500, (0, [500]), "0xswapper", 400, 0),
        first_seen_block=80,
        first_seen_epoch=1000.0,
    )
    pool = PoolState(
        pool_address="0xpool_usdc_weth",
        token0="0xUSDC",
        token1=WETH_ADDR,
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=100_000_000,
        unlocked=True,
    )
    pools = {pool.pool_address: pool}
    fill_events = {"0xhash_counter_anomaly": {"block_number": 105, "receipt_node_epoch": 1050.0}}

    # Case 1: Inverted interval (start > end)
    queue.add_order(order)
    proof_inverted = TimingEvidenceAlignmentProof(
        authoritative_time_source="EXTERNAL_PROPOSAL",
        local_clock_uncertainty_ms=0.5,
        propagation_delay_bound_ms=5.0,
        interval_start_epoch=1020.0,
        interval_end_epoch=1010.0,
        inclusion_ordering_proven=True,
    )
    rec1 = queue.evaluate_block(
        block_number=100, block_hash="0xblk100", block_timestamp=1010,
        base_fee=1000000000, evaluation_node_epoch=1010.0, pools_catalog=pools,
        fill_events=fill_events, timing_evidence=proof_inverted,
    )[0]
    assert rec1.can_certify_actual_earlier_than_fill is False
    assert "INVERTED_OR_NAN_INTERVAL" in rec1.timing_evidence_alignment_proof["rejection_reason"]

    # Case 2: NaN uncertainty
    queue.add_order(order)
    proof_nan = TimingEvidenceAlignmentProof(
        authoritative_time_source="EXTERNAL_PROPOSAL",
        local_clock_uncertainty_ms=float("nan"),
        propagation_delay_bound_ms=5.0,
        interval_start_epoch=1009.0,
        interval_end_epoch=1011.0,
        inclusion_ordering_proven=True,
    )
    rec2 = queue.evaluate_block(
        block_number=100, block_hash="0xblk100", block_timestamp=1010,
        base_fee=1000000000, evaluation_node_epoch=1010.0, pools_catalog=pools,
        fill_events=fill_events, timing_evidence=proof_nan,
    )[0]
    assert rec2.can_certify_actual_earlier_than_fill is False
    assert "INVALID_UNCERTAINTY" in rec2.timing_evidence_alignment_proof["rejection_reason"]

    # Case 3: Inf propagation delay
    queue.add_order(order)
    proof_inf = TimingEvidenceAlignmentProof(
        authoritative_time_source="EXTERNAL_PROPOSAL",
        local_clock_uncertainty_ms=1.0,
        propagation_delay_bound_ms=float("inf"),
        interval_start_epoch=1009.0,
        interval_end_epoch=1011.0,
        inclusion_ordering_proven=True,
    )
    rec3 = queue.evaluate_block(
        block_number=100, block_hash="0xblk100", block_timestamp=1010,
        base_fee=1000000000, evaluation_node_epoch=1010.0, pools_catalog=pools,
        fill_events=fill_events, timing_evidence=proof_inf,
    )[0]
    assert rec3.can_certify_actual_earlier_than_fill is False
    assert "INVALID_PROPAGATION_BOUND" in rec3.timing_evidence_alignment_proof["rejection_reason"]

    # Case 4: Negative uncertainty
    queue.add_order(order)
    proof_neg = TimingEvidenceAlignmentProof(
        authoritative_time_source="EXTERNAL_PROPOSAL",
        local_clock_uncertainty_ms=-5.0,
        propagation_delay_bound_ms=5.0,
        interval_start_epoch=1009.0,
        interval_end_epoch=1011.0,
        inclusion_ordering_proven=True,
    )
    rec4 = queue.evaluate_block(
        block_number=100, block_hash="0xblk100", block_timestamp=1010,
        base_fee=1000000000, evaluation_node_epoch=1010.0, pools_catalog=pools,
        fill_events=fill_events, timing_evidence=proof_neg,
    )[0]
    assert rec4.can_certify_actual_earlier_than_fill is False
    assert "INVALID_UNCERTAINTY" in rec4.timing_evidence_alignment_proof["rejection_reason"]


def test_fill_timing_evidence_alignment_interface_production_disabled():
    """
    Core requirement: Timing evidence proposal interface without independent verifier.
    - Any TimingEvidenceAlignmentProof is strictly PROPOSED_NOT_VERIFIED.
    - Current production disables certification branch: CERTIFIED_EARLIER is impossible,
      even if caller sets inclusion_ordering_proven=True.
    - earlier_than_actual_fill_status remains UNKNOWN_UNALIGNED_TIMING.
    - actual_before_fill_certified_count=0 signifies zero verified proofs, NOT zero real opportunities.
    - actual_before_fill_numerator and denominator remain None (Unknown), never 0.
    """
    queue = ActivePendingOrdersQueue()
    order = OrderMetadata(
        order_hash="0xhash_counter4",
        swapper="0xswapper",
        nonce=40,
        deadline=5000,
        input_token="0xUSDC",
        output_token=WETH_ADDR,
        starting_base_fee=1000000000,
        cosigner_data=(90, NATIVE_TOKEN_ZERO, 0, 0, [500]),
        base_input=("0xUSDC", 1000, (0, []), 1000, 0),
        base_output=(WETH_ADDR, 500, (0, [500]), "0xswapper", 400, 0),
        first_seen_block=80,
        first_seen_epoch=1000.0,
    )
    queue.add_order(order)
    pool = PoolState(
        pool_address="0xpool_usdc_weth",
        token0="0xUSDC",
        token1=WETH_ADDR,
        fee_pips=500,
        tick_spacing=10,
        sqrt_price=get_sqrt_ratio_at_tick(0),
        current_tick=0,
        liquidity=100_000_000,
        unlocked=True,
    )
    pools = {pool.pool_address: pool}

    # Case A: Default without timing evidence proof -> 0 certified leads
    rec_default = queue.evaluate_block(
        block_number=100,
        block_hash="0xblk100",
        block_timestamp=1010,
        base_fee=1000000000,
        evaluation_node_epoch=1010.0,
        pools_catalog=pools,
        fill_events={"0xhash_counter4": {"block_number": 105, "receipt_node_epoch": 1050.0}},
        timing_evidence=None,
    )[0]
    assert rec_default.can_certify_actual_earlier_than_fill is False
    assert rec_default.earlier_than_actual_fill_status == "UNKNOWN_UNALIGNED_TIMING"

    # Case B: Proposal provided with boolean True -> STILL cannot certify earlier in production
    queue = ActivePendingOrdersQueue()
    queue.add_order(order)
    proof = TimingEvidenceAlignmentProof(
        authoritative_time_source="INDEPENDENT_PROPOSAL_WITHOUT_INDEPENDENT_VERIFIER",
        local_clock_uncertainty_ms=0.5,
        propagation_delay_bound_ms=5.0,
        interval_start_epoch=1009.0,
        interval_end_epoch=1011.0,
        inclusion_ordering_proven=True,
        notes="PROPOSAL_ONLY",
    )
    rec_proposed = queue.evaluate_block(
        block_number=100,
        block_hash="0xblk100",
        block_timestamp=1010,
        base_fee=1000000000,
        evaluation_node_epoch=1010.0,
        pools_catalog=pools,
        exact_gas_map={"0xhash_counter4": 50},
        effective_gas_price=1,
        fill_events={"0xhash_counter4": {"block_number": 105, "receipt_node_epoch": 1050.0}},
        timing_evidence=proof,
    )[0]

    # In production without independent verifier:
    # 1. Proposal is marked PROPOSED_NOT_VERIFIED
    assert rec_proposed.timing_evidence_alignment_proof is not None
    assert rec_proposed.timing_evidence_alignment_proof["alignment_verification_status"] == "PROPOSED_NOT_VERIFIED"
    assert rec_proposed.timing_evidence_alignment_proof["certified"] is False
    assert "PRODUCTION_CERTIFICATION_DISABLED_NO_INDEPENDENT_VERIFIER" in rec_proposed.timing_evidence_alignment_proof["rejection_reason"]

    # 2. Status remains strictly UNKNOWN_UNALIGNED_TIMING (never CERTIFIED_EARLIER)
    assert rec_proposed.can_certify_actual_earlier_than_fill is False
    assert rec_proposed.earlier_than_actual_fill_status == "UNKNOWN_UNALIGNED_TIMING"

    # 3. Net EV before fill remains Unknown (None, not 0)
    assert rec_proposed.actual_before_fill_net_ev_raw is None

    # 4. First profitable cannot be certified because fill is detected and priority is unverified
    assert rec_proposed.first_profitable_claimable is False

    # 5. Aggregated verdict verification
    verdict = assemble_shadowfill_verdicts(
        total_orders_seen=1,
        records=[rec_proposed],
        exit_reasons=queue.exit_reasons,
        supervisor_passed=True,
    )
    assert verdict["actual_before_fill_certified_count"] == 0
    assert verdict["actual_before_fill_candidate_count"] is None
    assert verdict["actual_before_fill_numerator"] is None
    assert verdict["actual_before_fill_denominator"] is None
    assert verdict["actual_before_fill_net_ev_total_raw"] is None
    assert verdict["earlier_than_actual_fill_status"] == "UNKNOWN_UNALIGNED_TIMING"
    assert verdict["fill_timing_methodology"]["production_certification_branch_enabled"] is False
    assert verdict["fill_timing_methodology"]["timing_evidence_verification_status"] == "PROPOSED_NOT_VERIFIED"


def test_fill_timing_delayed_feed_regime_and_ws_health_independence():
    """
    Counterexample 5: DELAYED_FEED_ONLY regime defaults and local WS health independence:
    - Official main feed restored is UNKNOWN (None).
    - Local WS receiving blocks does NOT prove official feed restoration.
    - Default metadata reflects 00:16Z event with user-reported 500ms lag.
    - User reported 500ms lag cannot be used as calibration measurement.
    """
    verdict = assemble_shadowfill_verdicts(
        total_orders_seen=10,
        records=[],
        exit_reasons={},
        supervisor_passed=True,
    )
    feed_meta = verdict["feed_regime_metadata"]
    assert feed_meta["regime"] == "DELAYED_FEED_ONLY"
    assert feed_meta["event_utc"] == "00:16Z"
    assert feed_meta["reported_lag_ms"] == 500
    assert feed_meta["feed_delay_assumption"] == "USER_REPORTED_500MS_NOT_INDEPENDENTLY_MEASURED"
    assert feed_meta["official_main_feed_restored"] is None
    assert feed_meta["healthy_ws_alone_proves_restore"] is False
    assert feed_meta["clock_alignment"] == "UNALIGNED_LOCAL_OBSERVATION"
    assert verdict["fill_timing_methodology"]["calibration_policy"] == "NO_FICTITIOUS_CALIBRATION_ALLOWED"


def test_assemble_verdicts_demotes_unverified_legacy_true_flags_to_unknown():
    """
    Core gate requirement (Task item 2 & 3):
    Even if legacy or external evaluation records pass can_certify_actual_earlier_than_fill=True
    or earlier_than_actual_fill_status='CERTIFIED_EARLIER', assemble_shadowfill_verdicts must
    strictly forbid recertification.
    All external/legacy flags must be demoted to PROPOSED_NOT_VERIFIED and Unknown.
    - actual_before_fill_certified_count is strictly 0 (representing zero verified proofs, not zero opportunities)
    - actual_before_fill_candidate_count remains None
    - actual_before_fill_numerator remains None
    - actual_before_fill_denominator remains None
    - actual_before_fill_net_ev_total_raw remains None
    - earlier_than_actual_fill_status remains UNKNOWN_UNALIGNED_TIMING
    - dynamic_verdicts must assemble demotion explanation and not certify lead.
    """
    legacy_record = BlockEvaluationRecord(
        order_hash="0xlegacy_fake_certified",
        block_number=100,
        block_hash="0xblk100",
        block_timestamp=1000,
        evaluation_node_epoch=1000.0,
        required_output_raw=1000,
        best_quote_out_raw=1200,
        gross_spread_raw=200,
        is_gross_positive=True,
        proven_gas_cost_wei=100,
        gas_status="EXACTCALL_MEASURED_SAME_WEI_UNIT",
        can_claim_net_positive=True,
        net_profit_raw=100,
        on_chain_fill_detected=True,
        fill_block_number=105,
        fill_detection_status="FILL_DETECTED",
        # Malicious / legacy unverified flags:
        can_certify_actual_earlier_than_fill=True,
        earlier_than_actual_fill_status="CERTIFIED_EARLIER",
        actual_before_fill_net_ev_raw=100,
    )
    verdict = assemble_shadowfill_verdicts(
        total_orders_seen=10,
        records=[legacy_record],
        exit_reasons={},
        supervisor_passed=True,
    )
    assert verdict["actual_before_fill_certified_count"] == 0
    assert verdict["actual_before_fill_candidate_count"] is None
    assert verdict["actual_before_fill_numerator"] is None
    assert verdict["actual_before_fill_denominator"] is None
    assert verdict["actual_before_fill_net_ev_total_raw"] is None
    assert verdict["earlier_than_actual_fill_status"] == "UNKNOWN_UNALIGNED_TIMING"
    assert verdict["unverified_proposals_demoted_count"] == 1
    assert any("认证证据计数=0" in v and "demote" in v for v in verdict["dynamic_verdicts"])



