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
