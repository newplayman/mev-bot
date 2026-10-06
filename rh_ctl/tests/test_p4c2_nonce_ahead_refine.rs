//! Item 4 follow-up: the pre-send "local nonce ahead of chain" verdict must distinguish an anomaly from a
//! poller snapshot that simply predates our own last send.
use rh_ctl::error::RefusalReason;
use rh_ctl::nonce::AtomicNonceSnapshot;
use rh_ctl::test_helpers::TestGateEnv;
use rh_ctl::{CheckOrder, Clock};
use std::sync::Arc;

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

fn first_order_sent(env: &TestGateEnv) -> Arc<AtomicNonceSnapshot> {
    let snap = Arc::new(AtomicNonceSnapshot::new(0, 0, env.clock.monotonic_now_ns()));
    env.gate.set_nonce_snapshot(snap.clone());
    env.clock.advance_ms(10);
    let o0 = order(env, "n0", 0);
    let mut p = env.gate.check_and_reserve(&o0).expect("nonce 0 == pending 0 passes");
    env.gate.commit_sent(&mut p, "0xaa".into(), 1).expect("commit");
    std::mem::forget(p);
    env.complete_order("n0");
    env.clock.advance_ms(10);
    snap
}

#[test]
fn snapshot_older_than_last_send_refuses_without_halting() {
    let env = TestGateEnv::new(0);
    let _snap = first_order_sent(&env);
    // snapshot still says pending=0 and was observed BEFORE our send -> cannot reflect nonce 0 yet
    let r = env.gate.check_and_reserve(&order(&env, "n1", 1)).unwrap_err();
    assert_eq!(r.reason, RefusalReason::NoncePollerStale);
    assert!(!env.gate.is_halted(), "transient staleness must not halt");
}

#[test]
fn two_ahead_snapshots_inside_grace_refuse_without_halting() {
    let env = TestGateEnv::new(0);
    let snap = first_order_sent(&env);
    // One post-commit poll can still precede node visibility, so it only refuses.
    snap.update(0, 0, env.clock.monotonic_now_ns());
    let r = env.gate.check_and_reserve(&order(&env, "n1-first", 1)).unwrap_err();
    assert_eq!(r.reason, RefusalReason::NoncePollerStale);
    assert!(!env.gate.is_halted());

    // A second distinct snapshot inside the grace still cannot contribute to a halt.
    env.clock.advance_ms(10);
    snap.update(0, 0, env.clock.monotonic_now_ns());
    let r = env.gate.check_and_reserve(&order(&env, "n1-second", 1)).unwrap_err();
    assert_eq!(r.reason, RefusalReason::NoncePollerStale);
    assert!(!env.gate.is_halted());
}

#[test]
fn two_ahead_snapshots_after_grace_halt_nonce_ahead() {
    let env = TestGateEnv::new(0);
    let snap = first_order_sent(&env);
    env.clock.advance_ms(500);
    snap.update(0, 0, env.clock.monotonic_now_ns());
    let r = env.gate.check_and_reserve(&order(&env, "n1-first-after-grace", 1)).unwrap_err();
    assert_eq!(r.reason, RefusalReason::NonceAheadOfChain);
    assert!(env.gate.is_halted());
    assert_eq!(env.gate.halt_reason().as_deref(), Some("NONCE_AHEAD_OF_CHAIN"));
}

#[test]
fn commit_then_not_yet_visible_snapshot_refuses_without_halting() {
    let env = TestGateEnv::new(0);
    let snap = first_order_sent(&env);
    // This RPC was issued before commit, but only returns 600 ms later while the node still
    // has not seen the transaction. Keep the poller's request-start timestamp in the snapshot.
    let issued_ns = snap.read().monotonic_ns;
    env.clock.advance_ms(600);
    snap.update(0, 0, issued_ns);
    let r = env.gate.check_and_reserve(&order(&env, "n1-lag", 1)).unwrap_err();
    assert_eq!(r.reason, RefusalReason::NoncePollerStale);
    assert!(!env.gate.is_halted(), "a just-after-commit lag is transient");
}

#[test]
fn ahead_snapshot_after_default_grace_halts() {
    let env = TestGateEnv::new(0);
    let snap = first_order_sent(&env);
    env.clock.advance_ms(500);
    snap.update(0, 0, env.clock.monotonic_now_ns());
    let r = env.gate.check_and_reserve(&order(&env, "n1-old", 1)).unwrap_err();
    assert_eq!(r.reason, RefusalReason::NonceAheadOfChain);
    assert!(env.gate.is_halted());
}

#[test]
fn continuously_stale_poller_halts_and_emits_alert() {
    let env = TestGateEnv::new(0);
    let snap = Arc::new(AtomicNonceSnapshot::new(0, 0, env.clock.monotonic_now_ns()));
    snap.set_alive(false);
    env.gate.set_nonce_snapshot(snap);
    let r = env.gate.check_and_reserve(&order(&env, "stale-1", 0)).unwrap_err();
    assert_eq!(r.reason, RefusalReason::NoncePollerStale);
    assert!(!env.gate.is_halted(), "initial stale observation only refuses");

    env.clock.advance_ms(10_001);
    env.gate.process_heartbeat(&rh_ctl::types::Heartbeat {
        seq: 3,
        ts_ms: env.clock.wall_now_ms(),
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000_000_000_000,
        lease_id: Some("lease-test-01".to_string()),
        lease_ttl_refreshed: true,
    });
    let r = env.gate.check_and_reserve(&order(&env, "stale-2", 0)).unwrap_err();
    assert_eq!(r.reason, RefusalReason::NoncePollerStale);
    assert!(env.gate.is_halted());
    assert_eq!(env.gate.halt_reason().as_deref(), Some("NONCE_POLLER_STALE_CONTINUOUS"));

    let mut events = String::new();
    for _ in 0..100 {
        events = std::fs::read_to_string(&env.events_path).unwrap_or_default();
        if events.contains("\"tag\":\"ALERT\"") { break; }
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    assert!(events.contains("\"tag\":\"ALERT\""), "missing ALERT event: {events}");
    assert!(events.contains("NONCE_POLLER_STALE_CONTINUOUS"), "missing stale alert reason: {events}");
}

#[test]
fn snapshot_observed_after_last_send_and_caught_up_passes() {
    let env = TestGateEnv::new(0);
    let snap = first_order_sent(&env);
    snap.update(1, 0, env.clock.monotonic_now_ns());
    let o1 = order(&env, "n1", 1);
    let p = env.gate.check_and_reserve(&o1).expect("caught-up snapshot passes");
    drop(p);
}
