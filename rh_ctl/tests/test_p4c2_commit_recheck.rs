//! P4d review item 1 / 10a: commit_sent re-checks `active && governor_ok` under the SAME lease
//! write lock that revoke / heartbeat take. A revoke (or governor_ok=false) that lands between
//! check_and_reserve and commit_sent must stop the order; after revoke_lease() has returned, no
//! commit_sent may succeed.
use rh_ctl::error::{CtlError, RefusalReason};
use rh_ctl::test_helpers::TestGateEnv;
use rh_ctl::types::{GrantLease, Heartbeat};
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
        other => panic!(
            "expected CommitRefused(NoValidLease), got {:?}",
            other.map(|o| o.order_id)
        ),
    }
    assert!(!permit.is_committed());
    assert_eq!(env.gate.local_nonce(), 0, "nonce must not advance");
    assert_eq!(
        env.gate.journal_for_test().current_seq(),
        seq_before,
        "no intent may be journaled"
    );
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
    assert!(
        env.gate.lease_is_active(),
        "precondition: lease itself is still active"
    );
    match env.gate.commit_sent(&mut permit, "0xabc".to_string(), 1) {
        Err(CtlError::CommitRefused(RefusalReason::GovernorNotOk)) => {}
        other => panic!(
            "expected CommitRefused(GovernorNotOk), got {:?}",
            other.map(|o| o.order_id)
        ),
    }
    assert_eq!(env.gate.local_nonce(), 0);
}

#[test]
fn unrevoked_commit_still_succeeds_control() {
    let env = TestGateEnv::new(0);
    let o = order(&env, "o-ok");
    let mut permit = env.gate.check_and_reserve(&o).expect("reserve");
    let sent = env
        .gate
        .commit_sent(&mut permit, "0xabc".to_string(), 1)
        .expect("commit");
    assert_eq!(sent.nonce, 0);
    assert_eq!(env.gate.local_nonce(), 1);
}

/// Forces revoke into the gap immediately before commit takes the lease writer lock. This kills
/// an implementation that performs its final validation on an unlocked snapshot.
#[test]
fn n2a_revoke_after_unlocked_precheck_before_writer_lock_refuses_commit() {
    let env = TestGateEnv::new(0);
    let lease_id = env.gate.current_lease_id();
    let barriers = Arc::new((Barrier::new(2), Barrier::new(2)));
    env.gate
        .set_commit_recheck_barrier_for_test(barriers.clone());
    let seq_before = env.gate.journal_for_test().current_seq();

    std::thread::scope(|scope| {
        let gate = env.gate.clone();
        let env_ref = &env;
        let worker = scope.spawn(move || {
            let o = order(env_ref, "o-gap");
            let mut permit = gate.check_and_reserve(&o).expect("reserve");
            gate.commit_sent(&mut permit, "0xabc".to_string(), 1)
        });
        barriers.0.wait();
        // Let the mutant perform its unlocked precheck and park at phase two.
        std::thread::sleep(std::time::Duration::from_millis(20));
        env.gate.revoke_lease(&lease_id, "deterministic-gap");
        barriers.1.wait();
        match worker.join().unwrap() {
            Err(CtlError::CommitRefused(RefusalReason::NoValidLease)) => {}
            other => panic!(
                "expected refusal after racing revoke, got {:?}",
                other.map(|o| o.order_id)
            ),
        }
    });
    assert_eq!(env.gate.local_nonce(), 0);
    assert_eq!(env.gate.journal_for_test().current_seq(), seq_before);
}

#[test]
fn replaced_lease_id_refuses_commit_for_old_permit() {
    let env = TestGateEnv::new(0);
    let o = order(&env, "o-old-lease");
    let mut permit = env.gate.check_and_reserve(&o).expect("reserve old lease");
    env.gate
        .grant_lease(&GrantLease {
            seq: 3,
            ts_ms: env.clock.wall_now_ms(),
            lease_id: "lease-replacement".to_string(),
            max_orders: 100,
            max_spend_wei: 10_000_000_000_000_000,
            max_gas_wei_per_order: 100_000_000_000_000,
            ttl_s: 3600,
            nonce_expected: 0,
        })
        .expect("replace active lease");

    let before = env.gate.journal_for_test().current_seq();
    assert!(matches!(
        env.gate.commit_sent(&mut permit, "0xabc".to_string(), 1),
        Err(CtlError::CommitRefused(RefusalReason::NoValidLease))
    ));
    assert_eq!(env.gate.current_lease_id(), "lease-replacement");
    assert_eq!(env.gate.local_nonce(), 0);
    assert_eq!(env.gate.journal_for_test().current_seq(), before);
}

#[test]
fn empty_lease_id_heartbeat_is_not_a_wildcard() {
    let env = TestGateEnv::new(0);
    let expiry_before = env.gate.current_lease_expiry_ns();
    env.clock.advance_ms(1_000);
    env.gate.process_heartbeat(&Heartbeat {
        seq: 3,
        ts_ms: env.clock.wall_now_ms(),
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000_000_000_000,
        lease_id: Some(String::new()),
        lease_ttl_refreshed: true,
    });
    assert_eq!(env.gate.current_lease_expiry_ns(), expiry_before);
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
    assert_eq!(
        violations, 0,
        "{violations} commits succeeded after revoke_lease() had returned"
    );
    assert_eq!(ok_before + refused, rounds);
    assert!(
        ok_before > 0 && refused > 0,
        "DEGENERATE: race did not exercise both orderings (ok={ok_before}, refused={refused})"
    );
}

struct EnvWithShutdown {
    _temp_dir: tempfile::TempDir,
    clock: Arc<rh_ctl::MockClock>,
    gate: Arc<rh_ctl::Gate>,
    shutdown_flag: Arc<AtomicBool>,
}

impl EnvWithShutdown {
    fn new(initial_nonce: u64) -> Self {
        use std::os::unix::fs::PermissionsExt;
        let temp_dir = tempfile::tempdir().expect("create temp dir");
        std::fs::set_permissions(temp_dir.path(), std::fs::Permissions::from_mode(0o700))
            .expect("set 0700");

        let state_file = temp_dir.path().join("submitter_state.json");
        let kill_file = temp_dir.path().join("LIVE_STOP");
        let journal_path = temp_dir.path().join("presend_intent.bin");
        let events_path = temp_dir.path().join("events.jsonl");

        let clock = Arc::new(rh_ctl::MockClock::new(1000));
        let state_flock = rh_ctl::StateFlock::acquire(&state_file);
        let kill_checker = rh_ctl::KillFileChecker::new(kill_file);
        let journal = Arc::new(rh_ctl::PresendJournal::open(&journal_path).expect("open journal"));
        let events = Arc::new(rh_ctl::EventsLogger::open(&events_path).expect("open events"));
        let tracker = Arc::new(rh_ctl::OutcomeTracker::new());

        let cfg = rh_ctl::GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 100,
            max_head_age_ms: 300,
            initial_nonce,
            executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
            require_nonce_snapshot: true,
            nonce_ahead_grace_ns: 0,
            poller_stale_bound_ns: 0,
            poller_continuous_stale_halt_ns: 0,
        };

        let shutdown_flag = Arc::new(AtomicBool::new(false));
        let gate = Arc::new(
            rh_ctl::Gate::new(
                clock.clone(),
                cfg,
                state_flock,
                kill_checker,
                journal,
                events,
                tracker,
            )
            .with_shutdown_flag(shutdown_flag.clone()),
        );

        let snapshot = Arc::new(rh_ctl::AtomicNonceSnapshot::new(
            initial_nonce,
            0,
            clock.monotonic_now_ns(),
        ));
        gate.set_nonce_snapshot(snapshot);

        gate.grant_lease(&GrantLease {
            seq: 1,
            ts_ms: 1000,
            lease_id: "lease-test-01".to_string(),
            max_orders: 100_000,
            max_spend_wei: 10_000_000_000_000_000,
            max_gas_wei_per_order: 100_000_000_000_000,
            ttl_s: 3600,
            nonce_expected: initial_nonce,
        })
        .expect("grant initial lease");

        gate.process_heartbeat(&Heartbeat {
            seq: 2,
            ts_ms: 1000,
            governor_ok: true,
            daily_remaining_wei: 1_000_000_000_000_000_000,
            lease_id: Some("lease-test-01".to_string()),
            lease_ttl_refreshed: true,
        });

        Self {
            _temp_dir: temp_dir,
            clock,
            gate,
            shutdown_flag,
        }
    }

    fn order(&self, id: &str) -> CheckOrder {
        CheckOrder {
            order_id: id.to_string(),
            quote_block: 100,
            head_block: 100,
            now_unix: self.clock.wall_now_ms() as f64 / 1000.0,
            nonce: 0,
            worst_case_wei: 1000,
        }
    }
}

/// Kills M16: commit-time shutdown check.
/// Reserve a permit, request shutdown, commit must be refused with RefusalReason::Halted.
#[test]
fn test_m16_shutdown_between_reserve_and_commit_refused() {
    let env = EnvWithShutdown::new(0);
    let o = env.order("o-m16-shutdown");
    let mut permit = env.gate.check_and_reserve(&o).expect("reserve");
    env.shutdown_flag.store(true, Ordering::SeqCst);

    let seq_before = env.gate.journal_for_test().current_seq();
    let r = env.gate.commit_sent(&mut permit, "0xabc".to_string(), 1);
    match r {
        Err(CtlError::CommitRefused(RefusalReason::Halted)) => {}
        other => panic!(
            "expected CommitRefused(Halted), got {:?}",
            other.map(|o| o.order_id)
        ),
    }
    assert!(!permit.is_committed());
    assert_eq!(env.gate.local_nonce(), 0, "nonce must not advance");
    assert_eq!(
        env.gate.journal_for_test().current_seq(),
        seq_before,
        "no intent may be journaled"
    );
    assert!(!env.gate.is_outcome_ack_pending());
    drop(permit);
    assert!(!env.gate.has_in_flight(), "in_flight released");
}

/// Kills M16: commit-time halted check.
/// Reserve a permit, halt the gate, commit must be refused with RefusalReason::Halted.
#[test]
fn test_m16_halt_between_reserve_and_commit_refused() {
    let env = TestGateEnv::new(0);
    let o = order(&env, "o-m16-halt");
    let mut permit = env.gate.check_and_reserve(&o).expect("reserve");
    env.gate.halt("test-halt");

    let seq_before = env.gate.journal_for_test().current_seq();
    let r = env.gate.commit_sent(&mut permit, "0xabc".to_string(), 1);
    match r {
        Err(CtlError::CommitRefused(RefusalReason::Halted)) => {}
        other => panic!(
            "expected CommitRefused(Halted), got {:?}",
            other.map(|o| o.order_id)
        ),
    }
    assert!(!permit.is_committed());
    assert_eq!(env.gate.local_nonce(), 0, "nonce must not advance");
    assert_eq!(
        env.gate.journal_for_test().current_seq(),
        seq_before,
        "no intent may be journaled"
    );
    assert!(!env.gate.is_outcome_ack_pending());
    drop(permit);
    assert!(!env.gate.has_in_flight(), "in_flight released");
}

/// Kills M16 with commit_recheck_barrier: racing shutdown into pre-writer-lock gap refuses commit.
#[test]
fn test_m16_shutdown_at_barrier_gap_refuses_commit() {
    let env = EnvWithShutdown::new(0);
    let barriers = Arc::new((Barrier::new(2), Barrier::new(2)));
    env.gate
        .set_commit_recheck_barrier_for_test(barriers.clone());
    let seq_before = env.gate.journal_for_test().current_seq();

    std::thread::scope(|scope| {
        let gate = env.gate.clone();
        let env_ref = &env;
        let worker = scope.spawn(move || {
            let o = env_ref.order("o-m16-barrier");
            let mut permit = gate.check_and_reserve(&o).expect("reserve");
            gate.commit_sent(&mut permit, "0xabc".to_string(), 1)
        });
        barriers.0.wait();
        std::thread::sleep(std::time::Duration::from_millis(20));
        env.shutdown_flag.store(true, Ordering::SeqCst);
        barriers.1.wait();
        match worker.join().unwrap() {
            Err(CtlError::CommitRefused(RefusalReason::Halted)) => {}
            other => panic!(
                "expected refusal after racing shutdown, got {:?}",
                other.map(|o| o.order_id)
            ),
        }
    });
    assert_eq!(env.gate.local_nonce(), 0);
    assert_eq!(env.gate.journal_for_test().current_seq(), seq_before);
}
