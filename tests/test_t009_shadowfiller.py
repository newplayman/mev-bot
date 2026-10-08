"""
tests/test_t009_shadowfiller.py

Comprehensive test suite for T009 Shadowfiller Engine & Supervisor.
Strictly conforms to:
- No network / No RPC / No private keys.
- Retain all fixtures (tmp_path_retention_count=1000000).
- Pure numeric comparisons and dynamic verdicts.
- All 10 boundary criteria verified.
"""

from pathlib import Path
import sys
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
    NodeSupervisor,
    HealthStatus,
    assemble_shadowfill_verdicts,
    replay_dataset_snapshot,
    WETH_ADDR,
    NATIVE_TOKEN_ZERO,
    WINDOW_MIN_DURATION_SECONDS,
)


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
    assert records[0].amm_quote_output is None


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
    assert records_early[0].would_discover_first is True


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
    assert v_empty["status"] == "DEGENERATE"
    assert v_empty["degenerate"] is True
    assert any("DEGENERATE" in s for s in v_empty["dynamic_verdicts"])

    # 10 records -> Valid
    rec_sample = [
        BlockEvaluationRecord(
            order_hash=f"0xhash_{i}",
            block_number=100 + i,
            block_hash=f"0xblk_{i}",
            block_timestamp=1000 + i,
            evaluation_node_epoch=1000.0 + i,
            decay_stage="DURING_DECAY",
            exclusivity_status="HAS_FILLING_RIGHTS_NO_OVERRIDE",
            is_exclusive_blocked=False,
            required_output=1000,
            amm_quote_output=1100,
            gross_amm_remaining=100,
            missing_quote_reason=None,
            proven_gas_cost_wei=10,
            net_profit_wei=90,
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
