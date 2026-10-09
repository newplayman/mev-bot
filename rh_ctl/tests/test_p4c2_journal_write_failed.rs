//! P4d review item 2 / 10b at gate level: every journal write failure latches halted with
//! JOURNAL_WRITE_FAILED (commit_sent, abort, report_outcome), and a halted gate refuses all orders.
use rh_ctl::error::{CtlError, RefusalReason};
use rh_ctl::test_helpers::TestGateEnv;
use rh_ctl::types::OutcomeResult;
use rh_ctl::{CheckOrder, Clock};
use std::sync::atomic::Ordering;

fn order(env: &TestGateEnv, id: &str, nonce: u64) -> CheckOrder {
    CheckOrder {
        order_id: id.to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: env.clock.wall_now_ms() as f64 / 1000.0,
        nonce,
        worst_case_wei: 1000,
    }
}

fn assert_halted_and_refuses(env: &TestGateEnv, nonce: u64) {
    assert!(env.gate.is_halted());
    let reason = env.gate.halt_reason().unwrap_or_default();
    assert!(reason.starts_with("JOURNAL_WRITE_FAILED"), "halt reason: {reason}");
    let next = order(env, "next", nonce);
    match env.gate.check_and_reserve(&next) {
        Err(r) => assert_eq!(r.reason, RefusalReason::Halted),
        Ok(_) => panic!("halted gate must refuse the next order"),
    }
}

#[test]
fn commit_sent_journal_failure_halts_with_journal_write_failed() {
    let env = TestGateEnv::new(0);
    let o = order(&env, "c1", 0);
    let mut permit = env.gate.check_and_reserve(&o).unwrap();
    env.gate.journal_for_test().sync_fault_hook().fail_sync.store(true, Ordering::SeqCst);
    let r = env.gate.commit_sent(&mut permit, "0xaa".into(), 1);
    assert!(matches!(r, Err(CtlError::Io(_))), "got {:?}", r.map(|o| o.order_id));
    env.gate.journal_for_test().sync_fault_hook().fail_sync.store(false, Ordering::SeqCst);
    drop(permit);
    assert_halted_and_refuses(&env, 0);
}

#[test]
fn abort_journal_failure_halts() {
    let env = TestGateEnv::new(0);
    let o = order(&env, "a1", 0);
    let permit = env.gate.check_and_reserve(&o).unwrap();
    env.gate.journal_for_test().sync_fault_hook().fail_sync.store(true, Ordering::SeqCst);
    let r = env.gate.abort(permit, "test abort");
    assert!(r.is_err());
    env.gate.journal_for_test().sync_fault_hook().fail_sync.store(false, Ordering::SeqCst);
    assert_halted_and_refuses(&env, 0);
}

#[test]
fn report_outcome_journal_failure_halts_and_keeps_slot_held() {
    let env = TestGateEnv::new(0);
    let o = order(&env, "r1", 0);
    let mut permit = env.gate.check_and_reserve(&o).unwrap();
    env.gate.commit_sent(&mut permit, "0xaa".into(), 1).unwrap();
    std::mem::forget(permit);
    env.gate.journal_for_test().sync_fault_hook().fail_sync.store(true, Ordering::SeqCst);
    let r = env.gate.report_outcome("r1", OutcomeResult::NotIncluded, 1000, None, None, Vec::new());
    assert!(r.is_err(), "outcome journal failure must surface: {:?}", r.map(|o| o.is_some()));
    env.gate.journal_for_test().sync_fault_hook().fail_sync.store(false, Ordering::SeqCst);
    assert_halted_and_refuses(&env, 1);
    assert!(env.gate.in_flight_for_test(), "slot stays held; the gate is halted so nothing can reuse it");
}

#[test]
fn outcome_ack_journal_failure_halts_and_keeps_pending_set() {
    let env = TestGateEnv::new(0);
    let o = order(&env, "ack_fail_1", 0);
    let mut permit = env.gate.check_and_reserve(&o).unwrap();
    env.gate.commit_sent(&mut permit, "0xbb".into(), 1).unwrap();
    std::mem::forget(permit);
    let res = env.gate.report_outcome(
        "ack_fail_1",
        OutcomeResult::Success,
        500,
        Some(100),
        Some(1),
        Vec::new(),
    ).unwrap();
    assert!(res.is_some());
    assert!(env.gate.is_outcome_ack_pending(), "outcome ack must be pending before ACK");

    // Inject sync failure on durable outcome_ack write
    env.gate.journal_for_test().sync_fault_hook().fail_sync.store(true, Ordering::SeqCst);
    let ack = rh_ctl::types::OutcomeAck {
        seq: 1,
        ts_ms: env.clock.wall_now_ms(),
        order_id: "ack_fail_1".into(),
        governor_ok: true,
        lease_remaining_orders: 10,
        lease_remaining_wei: 1000,
    };
    env.gate.process_outcome_ack(&ack);
    env.gate.journal_for_test().sync_fault_hook().fail_sync.store(false, Ordering::SeqCst);

    // Assert: Gate must be halted with JOURNAL_WRITE_FAILED, outcome_ack_pending must NOT have been cleared!
    assert!(env.gate.is_halted(), "Gate must halt on outcome_ack journal append failure");
    let reason = env.gate.halt_reason().unwrap_or_default();
    assert!(reason.starts_with("JOURNAL_WRITE_FAILED"), "halt reason must start with JOURNAL_WRITE_FAILED: {reason}");
    assert!(env.gate.is_outcome_ack_pending(), "outcome_ack_pending must remain true on write failure");

    // Next order must be refused due to Halted
    let next = order(&env, "next_blocked", 1);
    match env.gate.check_and_reserve(&next) {
        Err(r) => assert_eq!(r.reason, RefusalReason::Halted),
        Ok(_) => panic!("Halted gate must refuse next order"),
    }

    // Gap 4 assertion: Journal state reconstruction proves durable consistency on failure
    let recovered_scan = env.gate.journal_for_test().hello_state_cached().expect("scan");
    assert!(
        recovered_scan.unacked_outcomes.iter().any(|(id, _)| id == "ack_fail_1"),
        "failed ACK append must leave outcome unacked on disk / replay"
    );
}

#[test]
fn outcome_ack_success_clears_pending_and_allows_next_order() {
    let env = TestGateEnv::new(0);
    let o = order(&env, "ack_ok_1", 0);
    let mut permit = env.gate.check_and_reserve(&o).unwrap();
    env.gate.commit_sent(&mut permit, "0xcc".into(), 1).unwrap();
    std::mem::forget(permit);
    let res = env.gate.report_outcome(
        "ack_ok_1",
        OutcomeResult::Success,
        500,
        Some(100),
        Some(1),
        Vec::new(),
    ).unwrap();
    assert!(res.is_some());
    assert!(env.gate.is_outcome_ack_pending());

    let ack = rh_ctl::types::OutcomeAck {
        seq: 1,
        ts_ms: env.clock.wall_now_ms(),
        order_id: "ack_ok_1".into(),
        governor_ok: true,
        lease_remaining_orders: 10,
        lease_remaining_wei: 1000,
    };
    env.gate.process_outcome_ack(&ack);

    assert!(!env.gate.is_halted());
    assert!(!env.gate.is_outcome_ack_pending(), "pending must be cleared on successful durable ACK");

    let snap = std::sync::Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(1, 0, env.clock.monotonic_now_ns()));
    env.gate.set_nonce_snapshot(snap);

    let next = order(&env, "next_allowed", 1);
    let r = env.gate.check_and_reserve(&next);
    assert!(r.is_ok(), "Next order should succeed after valid ACK, got: {:?}", r.err());

    // Gap 4 assertion: Journal state reconstruction proves durable ACK consistency on success
    let recovered_scan = env.gate.journal_for_test().hello_state_cached().expect("scan");
    assert!(
        !recovered_scan.unacked_outcomes.iter().any(|(id, _)| id == "ack_ok_1"),
        "successful durable ACK must clear unacked outcome from disk / replay"
    );
}

#[test]
fn unmatched_order_ack_does_not_clear_pending() {
    let env = TestGateEnv::new(0);
    let o = order(&env, "ack_mismatch_1", 0);
    let mut permit = env.gate.check_and_reserve(&o).unwrap();
    env.gate.commit_sent(&mut permit, "0xdd".into(), 1).unwrap();
    std::mem::forget(permit);
    let _ = env.gate.report_outcome(
        "ack_mismatch_1",
        OutcomeResult::Success,
        500,
        Some(100),
        Some(1),
        Vec::new(),
    ).unwrap();
    assert!(env.gate.is_outcome_ack_pending());

    let wrong_ack = rh_ctl::types::OutcomeAck {
        seq: 1,
        ts_ms: env.clock.wall_now_ms(),
        order_id: "different_order_id".into(),
        governor_ok: true,
        lease_remaining_orders: 10,
        lease_remaining_wei: 1000,
    };
    env.gate.process_outcome_ack(&wrong_ack);

    assert!(!env.gate.is_halted());
    assert!(env.gate.is_outcome_ack_pending(), "mismatched order ACK must NOT clear pending");

    let snap = std::sync::Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(1, 0, env.clock.monotonic_now_ns()));
    env.gate.set_nonce_snapshot(snap);

    let next = order(&env, "next_blocked", 1);
    match env.gate.check_and_reserve(&next) {
        Err(r) => assert_eq!(r.reason, RefusalReason::PreviousOutcomeAckPending),
        Ok(_) => panic!("Gate must refuse next order while pending outcome ack exists"),
    }
}

