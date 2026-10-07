//! Item 4 follow-up: the pre-send "local nonce ahead of chain" verdict must distinguish an anomaly from a
//! poller snapshot that simply predates our own last send.
use rh_ctl::error::RefusalReason;
use rh_ctl::nonce::AtomicNonceSnapshot;
use rh_ctl::server::{ControlPlaneServer, ServerConfig};
use rh_ctl::test_helpers::TestGateEnv;
use rh_ctl::{CheckOrder, Clock};
use std::io::BufRead;
use std::os::unix::net::UnixStream;
use std::sync::Arc;
use std::time::Duration;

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
    let mut p = env
        .gate
        .check_and_reserve(&o0)
        .expect("nonce 0 == pending 0 passes");
    env.gate
        .commit_sent(&mut p, "0xaa".into(), 1)
        .expect("commit");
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
    let r = env
        .gate
        .check_and_reserve(&order(&env, "n1", 1))
        .unwrap_err();
    assert_eq!(r.reason, RefusalReason::NonceAheadWithinGrace);
    assert!(!env.gate.is_halted(), "transient staleness must not halt");
}

#[test]
fn zero_timestamp_snapshot_is_stale_within_normal_bound() {
    let env = TestGateEnv::new(0);
    let snap = Arc::new(AtomicNonceSnapshot::new(0, 0, 0));
    env.gate.set_nonce_snapshot(snap);
    let refusal = env
        .gate
        .check_and_reserve(&order(&env, "zero-time", 0))
        .unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::NoncePollerStale);
    assert!(!env.gate.is_halted());
}

#[test]
fn two_ahead_snapshots_inside_grace_refuse_without_halting() {
    let env = TestGateEnv::new(0);
    let snap = first_order_sent(&env);
    // One post-commit poll can still precede node visibility, so it only refuses.
    snap.update(0, 0, env.clock.monotonic_now_ns());
    let r = env
        .gate
        .check_and_reserve(&order(&env, "n1-first", 1))
        .unwrap_err();
    assert_eq!(r.reason, RefusalReason::NonceAheadWithinGrace);
    assert!(!env.gate.is_halted());

    // A second distinct snapshot inside the grace still cannot contribute to a halt.
    env.clock.advance_ms(10);
    snap.update(0, 0, env.clock.monotonic_now_ns());
    let r = env
        .gate
        .check_and_reserve(&order(&env, "n1-second", 1))
        .unwrap_err();
    assert_eq!(r.reason, RefusalReason::NonceAheadWithinGrace);
    assert!(!env.gate.is_halted());
}

#[test]
fn nonce_ahead_before_any_send_halts_immediately() {
    let env = TestGateEnv::new(1);
    env.refresh_nonce_snapshot(0);
    let refusal = env
        .gate
        .check_and_reserve(&order(&env, "ahead-before-send", 1))
        .unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::NonceAheadOfChain);
    assert!(env.gate.is_halted());
    assert_eq!(env.gate.halt_reason().as_deref(), Some("NONCE_AHEAD_OF_CHAIN"));
}

#[test]
fn two_ahead_snapshots_after_grace_halt_nonce_ahead() {
    let env = TestGateEnv::new(0);
    let snap = first_order_sent(&env);
    env.clock.advance_ms(500);
    snap.update(0, 0, env.clock.monotonic_now_ns());
    let r = env
        .gate
        .check_and_reserve(&order(&env, "n1-first-after-grace", 1))
        .unwrap_err();
    assert_eq!(r.reason, RefusalReason::NonceAheadOfChain);
    assert!(env.gate.is_halted());
    assert_eq!(
        env.gate.halt_reason().as_deref(),
        Some("NONCE_AHEAD_OF_CHAIN")
    );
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
    let r = env
        .gate
        .check_and_reserve(&order(&env, "n1-lag", 1))
        .unwrap_err();
    assert_eq!(r.reason, RefusalReason::NonceAheadWithinGrace);
    assert!(
        !env.gate.is_halted(),
        "a just-after-commit lag is transient"
    );
}

#[test]
fn ahead_snapshot_after_default_grace_halts() {
    let env = TestGateEnv::new(0);
    let snap = first_order_sent(&env);
    env.clock.advance_ms(500);
    snap.update(0, 0, env.clock.monotonic_now_ns());
    let r = env
        .gate
        .check_and_reserve(&order(&env, "n1-old", 1))
        .unwrap_err();
    assert_eq!(r.reason, RefusalReason::NonceAheadOfChain);
    assert!(env.gate.is_halted());
}

#[test]
fn continuously_stale_poller_halts_and_emits_alert() {
    let env = TestGateEnv::new(0);
    let snap = Arc::new(AtomicNonceSnapshot::new(0, 0, env.clock.monotonic_now_ns()));
    snap.set_alive(false);
    env.gate.set_nonce_snapshot(snap);
    let r = env
        .gate
        .check_and_reserve(&order(&env, "stale-1", 0))
        .unwrap_err();
    assert_eq!(r.reason, RefusalReason::NoncePollerStale);
    assert!(
        !env.gate.is_halted(),
        "initial stale observation only refuses"
    );

    env.clock.advance_ms(10_001);
    env.gate.process_heartbeat(&rh_ctl::types::Heartbeat {
        seq: 3,
        ts_ms: env.clock.wall_now_ms(),
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000_000_000_000,
        lease_id: Some("lease-test-01".to_string()),
        lease_ttl_refreshed: true,
    });
    let r = env
        .gate
        .check_and_reserve(&order(&env, "stale-2", 0))
        .unwrap_err();
    assert_eq!(r.reason, RefusalReason::NoncePollerStale);
    assert!(env.gate.is_halted());
    assert_eq!(
        env.gate.halt_reason().as_deref(),
        Some("NONCE_POLLER_STALE_CONTINUOUS")
    );

    let mut events = String::new();
    for _ in 0..100 {
        events = std::fs::read_to_string(&env.events_path).unwrap_or_default();
        if events.contains("\"tag\":\"ALERT\"") {
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    assert!(
        events.contains("\"tag\":\"ALERT\""),
        "missing ALERT event: {events}"
    );
    assert!(
        events.contains("\"event_type\":\"alert\""),
        "ALERT missing from durable events ring: {events}"
    );
    assert!(
        events.contains("NONCE_POLLER_STALE_CONTINUOUS"),
        "missing stale alert reason: {events}"
    );
}

#[test]
fn server_periodically_escalates_stale_poller_without_orders() {
    let env = TestGateEnv::new(0);
    env.gate.set_poller_health_bounds_for_test(0, 5_000_000);
    let snap = Arc::new(AtomicNonceSnapshot::new(0, 0, env.clock.monotonic_now_ns()));
    snap.set_alive(false);
    env.gate.set_nonce_snapshot(snap);
    let server = ControlPlaneServer::start(
        ServerConfig {
            socket_path: env.sock_path.clone(),
            instance_id: "stale-poller-test".into(),
            version: "0.3".into(),
            mode: "live".into(),
            address: "0x1234567890abcdef1234567890abcdef12345678".into(),
            executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".into(),
            armed: true,
            trace_path: None,
        },
        env.gate.clone(),
        env.clock.clone(),
    )
    .expect("start control plane server");

    let mut stream = None;
    for _ in 0..100 {
        if let Ok(s) = UnixStream::connect(&env.sock_path) {
            stream = Some(s);
            break;
        }
        std::thread::sleep(Duration::from_millis(5));
    }
    let stream = stream.expect("connect bridge client");
    stream
        .set_read_timeout(Some(Duration::from_secs(1)))
        .unwrap();
    let mut reader = std::io::BufReader::new(stream);
    let mut line = String::new();
    reader.read_line(&mut line).expect("read hello");
    assert!(
        line.contains("\"type\":\"hello\""),
        "expected hello: {line}"
    );

    env.clock.advance_ms(10);
    let mut saw_halted = false;
    for _ in 0..20 {
        line.clear();
        reader.read_line(&mut line).expect("read bridge event");
        if line.contains("\"type\":\"halted\"") {
            assert!(line.contains("NONCE_POLLER_STALE_CONTINUOUS"));
            saw_halted = true;
            break;
        }
    }
    assert!(saw_halted, "periodic stale escalation did not reach bridge");
    assert_eq!(
        env.gate.halt_reason().as_deref(),
        Some("NONCE_POLLER_STALE_CONTINUOUS")
    );
    drop(reader);
    server.shutdown();

    let mut events = String::new();
    for _ in 0..100 {
        events = std::fs::read_to_string(&env.events_path).unwrap_or_default();
        if events.contains("NONCE_POLLER_STALE_CONTINUOUS") {
            break;
        }
        std::thread::sleep(Duration::from_millis(5));
    }
    assert!(
        events.contains("\"tag\":\"ALERT\""),
        "missing ALERT event: {events}"
    );
    assert!(
        events.contains("\"event_type\":\"halted\""),
        "missing durable halted event: {events}"
    );
    assert!(
        events.contains("\"event_type\":\"alert\""),
        "ALERT missing from durable events ring: {events}"
    );
}

#[test]
fn snapshot_observed_after_last_send_and_caught_up_passes() {
    let env = TestGateEnv::new(0);
    let snap = first_order_sent(&env);
    snap.update(1, 0, env.clock.monotonic_now_ns());
    let o1 = order(&env, "n1", 1);
    let p = env
        .gate
        .check_and_reserve(&o1)
        .expect("caught-up snapshot passes");
    drop(p);
}
