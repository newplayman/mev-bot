//! Integration & state-machine tests for P4 Gate ACK and timeout transitions.
//!
//! Covers the 6 critical cross-state transition assertions:
//! 1. commit_sent sets outcome_ack_pending, refusing subsequent reservations even after permit drops.
//! 2. Mismatched order_id in OutcomeAck does not clear outcome_ack_pending; matched ACK clears it.
//! 3. OutcomeAck with governor_ok=false halts the Gate and latches refusal.
//! 4. 30s timeout durable outcome releases in_flight slot but RETAINS outcome_ack_pending, refusing next reserve.
//! 5. 30s timeout durable outcome journal write failure halts the Gate and holds the in_flight slot.
//! 6. OutcomeAck journal write failure clears in-memory pending flag without halting (logs event only).

use rh_ctl::error::{CtlError, RefusalReason};
use rh_ctl::test_helpers::TestGateEnv;
use rh_ctl::types::{OutcomeAck, OutcomeResult};
use rh_ctl::{CheckOrder, Clock};
use std::fs;
use std::sync::atomic::Ordering;

fn make_order(env: &TestGateEnv, id: &str, nonce: u64) -> CheckOrder {
    CheckOrder {
        order_id: id.to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: env.clock.wall_now_ms() as f64 / 1000.0,
        nonce,
        worst_case_wei: 1000,
    }
}

/// 1. commit_sent后ACK pending / 第二reserve拒绝
#[test]
fn test_ack_pending_blocks_second_reserve_after_commit_sent() {
    let env = TestGateEnv::new(100);
    let o1 = make_order(&env, "ord-1", 100);
    let o2 = make_order(&env, "ord-2", 101);

    // Reserve order 1
    let mut permit1 = env.gate.check_and_reserve(&o1).expect("reserve ord-1");
    assert!(env.gate.has_in_flight(), "ord-1 is in flight");

    // Phase 0: While permit1 is alive before commit_sent, second reserve is refused due to InFlightFull
    let res_during_flight = env.gate.check_and_reserve(&o2);
    assert!(res_during_flight.is_err());
    assert_eq!(
        res_during_flight.unwrap_err().reason,
        RefusalReason::InFlightFull,
        "second reserve must be refused with InFlightFull while slot is occupied"
    );

    // Commit sent for order 1
    let sent = env
        .gate
        .commit_sent(&mut permit1, "0xmocktxhash1".to_string(), 1000)
        .expect("commit_sent ord-1");
    assert_eq!(sent.nonce, 100);
    assert_eq!(env.gate.local_nonce(), 101);
    assert!(
        env.gate.is_outcome_ack_pending(),
        "commit_sent must set outcome_ack_pending"
    );

    // Drop permit1: because it was committed, Permit::drop does NOT release in_flight
    drop(permit1);
    assert!(
        env.gate.has_in_flight(),
        "committed permit drop preserves in_flight until settlement/timeout"
    );

    // Phase 1: Between commit_sent and report_outcome, second reserve is blocked by InFlightFull
    env.refresh_nonce_snapshot(101);
    let res_before_outcome = env.gate.check_and_reserve(&o2);
    assert!(res_before_outcome.is_err());
    assert_eq!(
        res_before_outcome.unwrap_err().reason,
        RefusalReason::InFlightFull,
        "order 2 must be refused due to InFlightFull while in flight"
    );

    // Report outcome: in_flight becomes false, but outcome_ack_pending remains true!
    env.gate
        .report_outcome(
            "ord-1",
            OutcomeResult::Success,
            500,
            Some(100),
            Some(1),
            vec![],
        )
        .expect("report_outcome ord-1");

    assert!(
        !env.gate.has_in_flight(),
        "report_outcome releases the in_flight slot"
    );
    assert!(
        env.gate.is_outcome_ack_pending(),
        "outcome_ack_pending must remain true after outcome until OutcomeAck"
    );

    // Phase 2: After report_outcome before OutcomeAck, second reserve is blocked by PreviousOutcomeAckPending
    let res_after_outcome = env.gate.check_and_reserve(&o2);
    assert!(res_after_outcome.is_err());
    assert_eq!(
        res_after_outcome.unwrap_err().reason,
        RefusalReason::PreviousOutcomeAckPending,
        "order 2 must be refused specifically due to PreviousOutcomeAckPending"
    );
    assert!(
        !env.gate.has_in_flight(),
        "refused reserve must not leak/hold in_flight slot"
    );
}

/// 2. 匹配ACK与错误order ACK
#[test]
fn test_outcome_ack_mismatched_order_does_not_clear_pending() {
    let env = TestGateEnv::new(100);
    let o1 = make_order(&env, "ord-1", 100);
    let o2 = make_order(&env, "ord-2", 101);

    let mut permit1 = env.gate.check_and_reserve(&o1).expect("reserve ord-1");
    env.gate
        .commit_sent(&mut permit1, "0xmocktxhash1".to_string(), 1000)
        .expect("commit_sent ord-1");
    drop(permit1);

    // Report outcome to release in_flight and enter the pure ACK-pending phase
    env.gate
        .report_outcome(
            "ord-1",
            OutcomeResult::Success,
            500,
            Some(100),
            Some(1),
            vec![],
        )
        .expect("report_outcome ord-1");
    assert!(!env.gate.has_in_flight());
    assert!(env.gate.is_outcome_ack_pending());

    env.refresh_nonce_snapshot(101);

    // Send OutcomeAck with MISMATCHED order_id ("ord-wrong")
    let wrong_ack = OutcomeAck {
        seq: env.gate.next_seq(),
        ts_ms: env.clock.wall_now_ms(),
        order_id: "ord-wrong".to_string(),
        governor_ok: true,
        lease_remaining_orders: 10,
        lease_remaining_wei: 1_000_000,
    };
    env.gate.process_outcome_ack(&wrong_ack);

    // outcome_ack_pending must STILL be true
    assert!(
        env.gate.is_outcome_ack_pending(),
        "mismatched order ACK must NOT clear outcome_ack_pending"
    );

    // Reserve o2 still refused with PreviousOutcomeAckPending
    let res_wrong = env.gate.check_and_reserve(&o2);
    assert!(res_wrong.is_err());
    assert_eq!(
        res_wrong.unwrap_err().reason,
        RefusalReason::PreviousOutcomeAckPending
    );

    // Send MATCHING OutcomeAck for ord-1
    let correct_ack = OutcomeAck {
        seq: env.gate.next_seq(),
        ts_ms: env.clock.wall_now_ms(),
        order_id: "ord-1".to_string(),
        governor_ok: true,
        lease_remaining_orders: 9,
        lease_remaining_wei: 999_500,
    };
    env.gate.process_outcome_ack(&correct_ack);

    // outcome_ack_pending is now cleared
    assert!(
        !env.gate.is_outcome_ack_pending(),
        "matching order ACK with governor_ok=true must clear outcome_ack_pending"
    );

    // Order 2 can now be reserved successfully
    let permit2 = env.gate.check_and_reserve(&o2).expect("reserve ord-2");
    assert!(!permit2.is_committed());
}

/// 3. governor拒绝后的halt
#[test]
fn test_outcome_ack_governor_not_ok_halts_gate() {
    let env = TestGateEnv::new(100);
    let o1 = make_order(&env, "ord-1", 100);
    let o2 = make_order(&env, "ord-2", 101);

    let mut permit1 = env.gate.check_and_reserve(&o1).expect("reserve ord-1");
    env.gate
        .commit_sent(&mut permit1, "0xmocktxhash1".to_string(), 1000)
        .expect("commit_sent ord-1");
    drop(permit1);

    // Send OutcomeAck with governor_ok = false for ord-1
    let neg_ack = OutcomeAck {
        seq: env.gate.next_seq(),
        ts_ms: env.clock.wall_now_ms(),
        order_id: "ord-1".to_string(),
        governor_ok: false,
        lease_remaining_orders: 10,
        lease_remaining_wei: 1_000_000,
    };
    env.gate.process_outcome_ack(&neg_ack);

    // Gate must immediately latch halted
    assert!(env.gate.is_halted(), "Gate must latch halted on governor_ok=false");
    let reason = env.gate.halt_reason().unwrap_or_default();
    assert!(
        reason.contains("outcome_ack governor_ok = false"),
        "halt reason: {reason}"
    );

    // Any subsequent reservation must fail with RefusalReason::Halted
    env.refresh_nonce_snapshot(101);
    let res = env.gate.check_and_reserve(&o2);
    assert!(res.is_err());
    assert_eq!(
        res.unwrap_err().reason,
        RefusalReason::Halted,
        "halted gate must refuse with Halted"
    );
}

/// 4. 30秒timeout durable outcome后inflight释放但ACK pending保留及reserve仍拒绝
#[test]
fn test_tracker_30s_timeout_releases_inflight_but_retains_ack_pending() {
    let env = TestGateEnv::new(100);
    let o1 = make_order(&env, "ord-timeout", 100);

    let mut permit1 = env.gate.check_and_reserve(&o1).expect("reserve ord-timeout");
    env.gate
        .commit_sent(&mut permit1, "0xmocktxhash1".to_string(), 1000)
        .expect("commit_sent");
    // Leave permit un-dropped (or dropped): in_flight is true
    assert!(env.gate.has_in_flight());

    // Advance 29.999s -> no timeout
    env.clock.advance_ms(29_999);
    let outcome = env.gate.poll_timeouts().expect("poll_timeouts");
    assert!(outcome.is_none(), "no timeout before 30s");
    assert!(env.gate.has_in_flight(), "still in flight at 29.999s");

    // Advance past 30.000s (e.g. +2ms -> 30.001s) -> triggers timeout
    env.clock.advance_ms(2);
    let outcome = env.gate.poll_timeouts().expect("poll_timeouts");
    assert!(outcome.is_some(), "timeout must trigger past 30s");
    let o = outcome.unwrap();
    assert_eq!(o.order_id, "ord-timeout");
    assert_eq!(o.result, OutcomeResult::ExpiredUnknown);

    // CRITICAL ASSERTION:
    // In-flight slot is released by poll_timeouts, but outcome_ack_pending is RETAINED!
    assert!(
        !env.gate.has_in_flight(),
        "poll_timeouts must release the in_flight slot"
    );
    assert!(
        env.gate.is_outcome_ack_pending(),
        "poll_timeouts does NOT clear outcome_ack_pending; gate must retain ACK pending"
    );

    // Reservation for next order must still be refused due to PreviousOutcomeAckPending
    env.refresh_nonce_snapshot(101);
    let o2_fresh = make_order(&env, "ord-next", 101);
    let res = env.gate.check_and_reserve(&o2_fresh);
    assert!(res.is_err());
    assert_eq!(
        res.unwrap_err().reason,
        RefusalReason::PreviousOutcomeAckPending,
        "next order must be refused because outcome_ack_pending was preserved"
    );
}

/// 5. timeout journal写失败halt / 持有槽
#[test]
fn test_tracker_timeout_journal_write_failure_halts_and_holds_slot() {
    let env = TestGateEnv::new(100);
    let o1 = make_order(&env, "ord-timeout-fail", 100);

    let mut permit1 = env.gate.check_and_reserve(&o1).expect("reserve");
    env.gate
        .commit_sent(&mut permit1, "0xmocktxhash1".to_string(), 1000)
        .expect("commit_sent");

    // Advance 30.001s to reach timeout
    env.clock.advance_ms(30_001);

    // Inject sync fault into presend journal before poll_timeouts
    env.gate
        .journal_for_test()
        .sync_fault_hook()
        .fail_sync
        .store(true, Ordering::SeqCst);

    let res = env.gate.poll_timeouts();
    assert!(
        matches!(res, Err(CtlError::Io(_))),
        "poll_timeouts must fail with Io error when journal sync fails: {:?}",
        res
    );

    // Restore fault hook
    env.gate
        .journal_for_test()
        .sync_fault_hook()
        .fail_sync
        .store(false, Ordering::SeqCst);

    // Gate must be halted with JOURNAL_WRITE_FAILED
    assert!(env.gate.is_halted(), "Gate must halt on journal write failure during timeout outcome");
    let reason = env.gate.halt_reason().unwrap_or_default();
    assert!(
        reason.starts_with("JOURNAL_WRITE_FAILED"),
        "halt reason must be JOURNAL_WRITE_FAILED: {reason}"
    );

    // Slot remains held (in_flight == true) because outcome was not made durable
    assert!(
        env.gate.in_flight_for_test(),
        "slot stays held on timeout journal write failure"
    );

    // Next order refused with Halted
    env.refresh_nonce_snapshot(101);
    let o2_fresh = make_order(&env, "ord-next", 101);
    let next_res = env.gate.check_and_reserve(&o2_fresh);
    assert!(next_res.is_err());
    assert_eq!(
        next_res.unwrap_err().reason,
        RefusalReason::Halted,
        "halted gate must refuse next reserve"
    );
}

/// 6. ACK journal失败的实际行为
///
/// 如实标注生产实现行为：
/// 在 `process_outcome_ack` 中，内存中的 `outcome_ack_pending` 在调用 `journal.append_outcome_ack` 之前就已置为 false。
/// 当 `journal.append_outcome_ack` 遇到 I/O 错误失败时，生产逻辑仅记录 `outcome_ack_journal_failed` 事件，
/// 并不调用 `self.halt()`，也不会回滚内存中的 pending 状态。
/// 因此 Gate 仍正常放行后续预约。本测试验证并如实记录此行为。
#[test]
fn test_outcome_ack_journal_failure_clears_memory_pending_and_logs_only() {
    let env = TestGateEnv::new(100);
    let o1 = make_order(&env, "ord-ack-fail", 100);

    let mut permit1 = env.gate.check_and_reserve(&o1).expect("reserve ord-ack-fail");
    env.gate
        .commit_sent(&mut permit1, "0xmocktxhash1".to_string(), 1000)
        .expect("commit_sent");
    drop(permit1);

    // Report outcome normally first
    env.gate
        .report_outcome(
            "ord-ack-fail",
            OutcomeResult::Success,
            500,
            Some(100),
            Some(1),
            vec![],
        )
        .expect("report_outcome");

    // Pre-condition: outcome_ack_pending is true
    assert!(env.gate.is_outcome_ack_pending());

    // Inject sync fault so append_outcome_ack fails
    env.gate
        .journal_for_test()
        .sync_fault_hook()
        .fail_sync
        .store(true, Ordering::SeqCst);

    let matching_ack = OutcomeAck {
        seq: env.gate.next_seq(),
        ts_ms: env.clock.wall_now_ms(),
        order_id: "ord-ack-fail".to_string(),
        governor_ok: true,
        lease_remaining_orders: 10,
        lease_remaining_wei: 1_000_000,
    };

    // Process outcome ACK
    env.gate.process_outcome_ack(&matching_ack);

    // Restore fault hook
    env.gate
        .journal_for_test()
        .sync_fault_hook()
        .fail_sync
        .store(false, Ordering::SeqCst);

    // Flush events queue to disk
    assert!(env.gate.events_for_test().flush_queue());

    // 实测实际行为验证：
    // 1. Gate 没有 halt
    assert!(
        !env.gate.is_halted(),
        "Production behavior: Gate does NOT halt on outcome_ack journal write failure"
    );

    // 2. 内存中的 outcome_ack_pending 已被清除为 false
    assert!(
        !env.gate.is_outcome_ack_pending(),
        "Production behavior: outcome_ack_pending is cleared in-memory before/regardless of journal failure"
    );

    // 3. events.jsonl 中确实记录了 outcome_ack_journal_failed 事件
    let events_content = fs::read_to_string(&env.events_path).expect("read events");
    assert!(
        events_content.contains("outcome_ack_journal_failed"),
        "events log must contain outcome_ack_journal_failed event: {events_content}"
    );

    // 4. 后续订单预约能够正常成功（非 fail-closed 阻断）
    env.refresh_nonce_snapshot(101);
    let o2_fresh = make_order(&env, "ord-next", 101);
    let res_next = env.gate.check_and_reserve(&o2_fresh);
    assert!(
        res_next.is_ok(),
        "Production behavior: subsequent reserve succeeds because in-memory pending was cleared"
    );
}
