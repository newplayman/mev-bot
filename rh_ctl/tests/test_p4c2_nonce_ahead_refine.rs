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
fn snapshot_observed_after_last_send_still_behind_halts_nonce_ahead() {
    let env = TestGateEnv::new(0);
    let snap = first_order_sent(&env);
    // a poll issued after our send still reports pending=0: the chain did not take nonce 0 -> anomaly
    snap.update(0, 0, env.clock.monotonic_now_ns());
    let r = env.gate.check_and_reserve(&order(&env, "n1", 1)).unwrap_err();
    assert_eq!(r.reason, RefusalReason::NonceAheadOfChain);
    assert!(env.gate.is_halted());
    assert_eq!(env.gate.halt_reason().as_deref(), Some("NONCE_AHEAD_OF_CHAIN"));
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
