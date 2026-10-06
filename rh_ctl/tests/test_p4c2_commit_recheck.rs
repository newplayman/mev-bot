//! P4d review item 1 / 10a: commit_sent re-checks `active && governor_ok` under the SAME lease
//! write lock that revoke / heartbeat take. A revoke (or governor_ok=false) that lands between
//! check_and_reserve and commit_sent must stop the order; after revoke_lease() has returned, no
//! commit_sent may succeed.
use rh_ctl::error::{CtlError, RefusalReason};
use rh_ctl::test_helpers::TestGateEnv;
use rh_ctl::{CheckOrder, Clock};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Barrier};

fn order(env: &TestGateEnv, id: &str) -> CheckOrder {
    CheckOrder {
        order_id: id.to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: env.clock.wall_now_ms() as f64 / 1000.0,
        nonce: 0,
        worst_case_wei: 1000,
    }
}

#[test]
fn revoke_between_reserve_and_commit_refuses_with_no_journal_debit_or_nonce_advance() {
    let env = TestGateEnv::new(0);
    let o = order(&env, "o-revoke");
    let mut permit = env.gate.check_and_reserve(&o).expect("reserve");
    let lease_before = env.gate.current_lease_id();
    env.gate.revoke_lease(&lease_before, "test");

    let seq_before = env.gate.journal_for_test().current_seq();
    let r = env.gate.commit_sent(&mut permit, "0xabc".to_string(), 1);
    match r {
        Err(CtlError::CommitRefused(RefusalReason::NoValidLease)) => {}
        other => panic!("expected CommitRefused(NoValidLease), got {:?}", other.map(|o| o.order_id)),
    }
    assert!(!permit.is_committed());
    assert_eq!(env.gate.local_nonce(), 0, "nonce must not advance");
    assert_eq!(env.gate.journal_for_test().current_seq(), seq_before, "no intent may be journaled");
    assert!(!env.gate.is_outcome_ack_pending());
    drop(permit);
    assert!(!env.gate.has_in_flight(), "in_flight released");
}

#[test]
fn governor_not_ok_between_reserve_and_commit_is_a_gate_level_refusal() {
    // Gate-level GovernorNotOk (previously only the harness main loop caught it): the connection-lost
    // path clears governor_ok WITHOUT touching the lease, isolating the governor re-check.
    let env = TestGateEnv::new(0);
    let o = order(&env, "o-gov");
    let mut permit = env.gate.check_and_reserve(&o).expect("reserve");
    env.gate.mark_connection_lost();
    assert!(env.gate.lease_is_active(), "precondition: lease itself is still active");
    match env.gate.commit_sent(&mut permit, "0xabc".to_string(), 1) {
        Err(CtlError::CommitRefused(RefusalReason::GovernorNotOk)) => {}
        other => panic!("expected CommitRefused(GovernorNotOk), got {:?}", other.map(|o| o.order_id)),
    }
    assert_eq!(env.gate.local_nonce(), 0);
}

#[test]
fn unrevoked_commit_still_succeeds_control() {
    let env = TestGateEnv::new(0);
    let o = order(&env, "o-ok");
    let mut permit = env.gate.check_and_reserve(&o).expect("reserve");
    let sent = env.gate.commit_sent(&mut permit, "0xabc".to_string(), 1).expect("commit");
    assert_eq!(sent.nonce, 0);
    assert_eq!(env.gate.local_nonce(), 1);
}

/// Concurrent revoke-vs-commit stress: commit_sent begun after revoke_lease() returned must never succeed.
#[test]
fn concurrent_revoke_vs_commit_zero_sends_after_revoke() {
    let rounds = 200usize;
    let (mut ok_before, mut refused, mut violations) = (0usize, 0usize, 0usize);
    for round in 0..rounds {
        let env = TestGateEnv::new(0);
        let o = order(&env, &format!("o-{round}"));
        let mut permit = env.gate.check_and_reserve(&o).expect("reserve");
        let lease_id = env.gate.current_lease_id();
        let revoked = Arc::new(AtomicBool::new(false));
        let barrier = Arc::new(Barrier::new(2));
        let (g2, r2, b2) = (env.gate.clone(), revoked.clone(), barrier.clone());
        // deterministic jitter so both orderings occur across rounds
        let jitter_revoker = (round * 7919) % 4000;
        let jitter_commit = (round * 104729 + 13) % 4000;
        let h = std::thread::spawn(move || {
            b2.wait();
            for _ in 0..jitter_revoker {
                std::hint::spin_loop();
            }
            g2.revoke_lease(&lease_id, "race");
            r2.store(true, Ordering::SeqCst);
        });
        barrier.wait();
        for _ in 0..jitter_commit {
            std::hint::spin_loop();
        }
        let revoked_before_call = revoked.load(Ordering::SeqCst);
        let res = env.gate.commit_sent(&mut permit, "0xabc".to_string(), 1);
        h.join().unwrap();
        match res {
            Ok(_) => {
                ok_before += 1;
                if revoked_before_call {
                    violations += 1;
                }
            }
            Err(CtlError::CommitRefused(_)) => refused += 1,
            Err(e) => panic!("unexpected error {e}"),
        }
    }
    println!("rounds={rounds} commit_ok={ok_before} refused={refused} violations={violations}");
    assert_eq!(violations, 0, "{violations} commits succeeded after revoke_lease() had returned");
    assert_eq!(ok_before + refused, rounds);
    assert!(ok_before > 0 && refused > 0, "DEGENERATE: race did not exercise both orderings (ok={ok_before}, refused={refused})");
}
