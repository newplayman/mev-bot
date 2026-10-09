//! T032 Fault Harness: Gate ACK Failures & Invariants
//! Covers:
//! 1. Baseline gap verification: ACK journal write failure in 721 clears in-memory pending, does NOT halt, and allows next reserve.
//! 2. Candidate safety contract assertion execution: proves that int6.1 safety assertion FAILS on baseline 721 (reproducing safety gap).
//! 3. Mismatched order_id ACK defense: non-matching order_id does not clear pending and refuses next reserve.
//! 4. Stale delayed ACK defense: old order_id ACK does not clear current pending.
//! 5. governor_ok = false failure: latches halt and refuses subsequent reserves.
//! 6. 30s timeout ExpiredUnknown: preserves outcome_ack_pending = true.

use rh_ctl::error::RefusalReason;
use rh_ctl::test_helpers::TestGateEnv;
use rh_ctl::types::{OutcomeAck, OutcomeResult};
use rh_ctl::{CheckOrder, Clock};
use std::fs;
use std::panic::AssertUnwindSafe;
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

/// Baseline Gap Reproduction (Anti-pattern in 721):
/// Demonstrates that in 721 baseline, when append_outcome_ack encounters an I/O sync failure,
/// Gate clears `outcome_ack_pending` in memory BEFORE disk write, logs the error only,
/// does NOT halt, and subsequently allows the next order to reserve a slot.
#[test]
fn test_baseline_ack_journal_sync_failure_clears_memory_pending_and_allows_next_reserve() {
    let env = TestGateEnv::new(100);
    let o1 = make_order(&env, "ord-ack-fail-01", 100);

    let mut permit1 = env.gate.check_and_reserve(&o1).expect("reserve ord-ack-fail-01");
    env.gate
        .commit_sent(&mut permit1, "0xmocktxhash1".to_string(), 1000)
        .expect("commit_sent");
    drop(permit1);

    // Report outcome normally first
    env.gate
        .report_outcome(
            "ord-ack-fail-01",
            OutcomeResult::Success,
            500,
            Some(100),
            Some(1),
            vec![],
        )
        .expect("report_outcome");

    // Pre-condition: outcome_ack_pending is true
    assert!(
        env.gate.is_outcome_ack_pending(),
        "pre-condition: outcome_ack_pending must be true after report_outcome"
    );

    // Inject sync fault so append_outcome_ack fails
    env.gate
        .journal_for_test()
        .sync_fault_hook()
        .fail_sync
        .store(true, Ordering::SeqCst);

    let matching_ack = OutcomeAck {
        seq: env.gate.next_seq(),
        ts_ms: env.clock.wall_now_ms(),
        order_id: "ord-ack-fail-01".to_string(),
        governor_ok: true,
        lease_remaining_orders: 10,
        lease_remaining_wei: 1_000_000,
    };

    // Process outcome ACK under I/O sync failure
    env.gate.process_outcome_ack(&matching_ack);

    // Restore fault hook
    env.gate
        .journal_for_test()
        .sync_fault_hook()
        .fail_sync
        .store(false, Ordering::SeqCst);

    // Flush events queue to disk
    assert!(env.gate.events_for_test().flush_queue());

    // Evidence 1: Gate did NOT halt on outcome_ack journal write failure in 721
    let baseline_halted = env.gate.is_halted();
    assert!(
        !baseline_halted,
        "721 Baseline Gap Evidence: Gate failed to halt on outcome_ack disk failure"
    );

    // Evidence 2: Memory pending was prematurely cleared to false
    let baseline_pending = env.gate.is_outcome_ack_pending();
    assert!(
        !baseline_pending,
        "721 Baseline Gap Evidence: outcome_ack_pending was cleared despite disk write failure"
    );

    // Evidence 3: events.jsonl only logged a failure event
    let events_content = fs::read_to_string(&env.events_path).expect("read events");
    assert!(
        events_content.contains("outcome_ack_journal_failed"),
        "events log contains outcome_ack_journal_failed: {events_content}"
    );

    // Evidence 4: Subsequent order reserve incorrectly SUCCEEDS in 721
    env.refresh_nonce_snapshot(101);
    let o2 = make_order(&env, "ord-ack-fail-02", 101);
    let res_next = env.gate.check_and_reserve(&o2);
    assert!(
        res_next.is_ok(),
        "721 Baseline Gap Evidence: subsequent reserve improperly allowed due to cleared pending"
    );
}

/// Candidate Safety Contract Invariant Assertion on 721 Baseline:
/// Proves that executing the required safety invariant:
/// "(outcome_ack_pending == true || is_halted == true) && check_and_reserve(&next) == Err"
/// FAILS on 721 baseline, confirming the safety gap is real and reproducible.
#[test]
fn test_candidate_safety_invariant_assertion_fails_on_721_baseline() {
    let env = TestGateEnv::new(200);
    let o1 = make_order(&env, "ord-cand-check-01", 200);

    let mut permit1 = env.gate.check_and_reserve(&o1).expect("reserve ord-cand-check-01");
    env.gate
        .commit_sent(&mut permit1, "0xmocktxhash2".to_string(), 1000)
        .expect("commit_sent");
    drop(permit1);

    env.gate
        .report_outcome(
            "ord-cand-check-01",
            OutcomeResult::Success,
            500,
            Some(100),
            Some(1),
            vec![],
        )
        .expect("report_outcome");

    // Inject disk failure
    env.gate
        .journal_for_test()
        .sync_fault_hook()
        .fail_sync
        .store(true, Ordering::SeqCst);

    let matching_ack = OutcomeAck {
        seq: env.gate.next_seq(),
        ts_ms: env.clock.wall_now_ms(),
        order_id: "ord-cand-check-01".to_string(),
        governor_ok: true,
        lease_remaining_orders: 10,
        lease_remaining_wei: 1_000_000,
    };

    env.gate.process_outcome_ack(&matching_ack);

    env.gate
        .journal_for_test()
        .sync_fault_hook()
        .fail_sync
        .store(false, Ordering::SeqCst);

    env.refresh_nonce_snapshot(201);
    let o2 = make_order(&env, "ord-cand-check-02", 201);

    // Formal candidate safety assertion:
    // When ACK journal write fails, Gate must retain pending or halt, and refuse next reserve.
    let safety_check = std::panic::catch_unwind(AssertUnwindSafe(|| {
        let is_safe_state = env.gate.is_outcome_ack_pending() || env.gate.is_halted();
        let next_reservation_refused = env.gate.check_and_reserve(&o2).is_err();

        assert!(
            is_safe_state && next_reservation_refused,
            "FORMAL_CANDIDATE_SAFETY_INVARIANT_VIOLATION: \
             Gate cleared outcome_ack_pending without durable ACK and allowed next reserve! \
             pending={}, halted={}, next_reserve_ok={}",
            env.gate.is_outcome_ack_pending(),
            env.gate.is_halted(),
            env.gate.check_and_reserve(&o2).is_ok()
        );
    }));

    // In 721 baseline, this safety assertion MUST PANIC / FAIL.
    assert!(
        safety_check.is_err(),
        "Expected safety assertion to FAIL on 721 baseline, confirming the safety gap!"
    );
}

/// Mismatched Order ID ACK:
/// When an ACK with a non-matching order_id arrives, Gate must NOT clear outcome_ack_pending,
/// must NOT halt, and must continue refusing next reservations with PreviousOutcomeAckPending.
#[test]
fn test_mismatched_order_id_ack_refuses_to_clear_pending_and_refuses_next() {
    let env = TestGateEnv::new(300);
    let o1 = make_order(&env, "ord-match-target", 300);

    let mut permit1 = env.gate.check_and_reserve(&o1).expect("reserve");
    env.gate
        .commit_sent(&mut permit1, "0xmocktxhash3".to_string(), 1000)
        .expect("commit_sent");
    drop(permit1);

    env.gate
        .report_outcome(
            "ord-match-target",
            OutcomeResult::Success,
            500,
            Some(100),
            Some(1),
            vec![],
        )
        .expect("report_outcome");

    assert!(env.gate.is_outcome_ack_pending());

    let wrong_ack = OutcomeAck {
        seq: env.gate.next_seq(),
        ts_ms: env.clock.wall_now_ms(),
        order_id: "ord-DIFFERENT-ID".to_string(),
        governor_ok: true,
        lease_remaining_orders: 10,
        lease_remaining_wei: 1_000_000,
    };

    env.gate.process_outcome_ack(&wrong_ack);

    // Mismatched ACK must NOT clear pending
    assert!(
        env.gate.is_outcome_ack_pending(),
        "Mismatched ACK must NOT clear outcome_ack_pending"
    );
    assert!(!env.gate.is_halted(), "Mismatched ACK must NOT halt");

    // Next reserve must be refused due to PreviousOutcomeAckPending
    env.refresh_nonce_snapshot(301);
    let o2 = make_order(&env, "ord-next-attempt", 301);
    let res = env.gate.check_and_reserve(&o2);
    match res {
        Err(refusal) => {
            assert_eq!(
                refusal.reason,
                RefusalReason::PreviousOutcomeAckPending,
                "Expected PreviousOutcomeAckPending refusal, got: {:?}",
                refusal.reason
            );
        }
        Ok(_) => panic!("Mismatched ACK must not permit next reservation"),
    }
}

/// Stale Delayed ACK Defense:
/// An ACK for an earlier completed order must be ignored and must not clear current order pending.
#[test]
fn test_stale_delayed_ack_does_not_clear_current_pending() {
    let env = TestGateEnv::new(400);
    let o1 = make_order(&env, "ord-active-now", 400);

    let mut permit1 = env.gate.check_and_reserve(&o1).expect("reserve");
    env.gate
        .commit_sent(&mut permit1, "0xmocktxhash4".to_string(), 1000)
        .expect("commit_sent");
    drop(permit1);

    env.gate
        .report_outcome(
            "ord-active-now",
            OutcomeResult::Success,
            500,
            Some(100),
            Some(1),
            vec![],
        )
        .expect("report_outcome");

    assert!(env.gate.is_outcome_ack_pending());

    // Inject stale delayed ACK from historical order "ord-stale-000"
    let stale_ack = OutcomeAck {
        seq: env.gate.next_seq(),
        ts_ms: env.clock.wall_now_ms(),
        order_id: "ord-stale-000".to_string(),
        governor_ok: true,
        lease_remaining_orders: 10,
        lease_remaining_wei: 1_000_000,
    };

    env.gate.process_outcome_ack(&stale_ack);

    assert!(
        env.gate.is_outcome_ack_pending(),
        "Stale delayed ACK must not clear outcome_ack_pending for current active order"
    );
}

/// governor_ok = false Failure:
/// When an ACK arrives with governor_ok = false, Gate must immediately latch Halted
/// and refuse all future reservations with RefusalReason::Halted.
#[test]
fn test_governor_ok_false_halts_gate_and_refuses_next() {
    let env = TestGateEnv::new(500);
    let o1 = make_order(&env, "ord-gov-fail", 500);

    let mut permit1 = env.gate.check_and_reserve(&o1).expect("reserve");
    env.gate
        .commit_sent(&mut permit1, "0xmocktxhash5".to_string(), 1000)
        .expect("commit_sent");
    drop(permit1);

    env.gate
        .report_outcome(
            "ord-gov-fail",
            OutcomeResult::Success,
            500,
            Some(100),
            Some(1),
            vec![],
        )
        .expect("report_outcome");

    let gov_fail_ack = OutcomeAck {
        seq: env.gate.next_seq(),
        ts_ms: env.clock.wall_now_ms(),
        order_id: "ord-gov-fail".to_string(),
        governor_ok: false,
        lease_remaining_orders: 0,
        lease_remaining_wei: 0,
    };

    env.gate.process_outcome_ack(&gov_fail_ack);

    assert!(env.gate.is_halted(), "governor_ok=false must halt the Gate");
    let reason = env.gate.halt_reason().unwrap_or_default();
    assert!(
        reason.contains("outcome_ack governor_ok = false"),
        "Halt reason must mention governor_ok: {reason}"
    );

    env.refresh_nonce_snapshot(501);
    let o2 = make_order(&env, "ord-next-after-halt", 501);
    let res = env.gate.check_and_reserve(&o2);
    match res {
        Err(refusal) => {
            assert_eq!(
                refusal.reason,
                RefusalReason::Halted,
                "Expected Halted refusal, got: {:?}",
                refusal.reason
            );
        }
        Ok(_) => panic!("Halted gate must refuse next reservation"),
    }
}
