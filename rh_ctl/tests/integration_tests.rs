use rh_ctl::clock::MockClock;
use rh_ctl::Clock;
use rh_ctl::error::{CtlError, RefusalReason};
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{CheckOrder, Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::server::{ControlPlaneServer, ServerConfig};
use rh_ctl::tracker::OutcomeTracker;
use rh_ctl::types::*;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};

/// Helper to create a secure test environment with 0700 directory permissions.
struct TestEnv {
    _temp_dir: tempfile::TempDir,
    sock_path: PathBuf,
    state_file: PathBuf,
    kill_file: PathBuf,
    journal_path: PathBuf,
    events_path: PathBuf,
}

impl TestEnv {
    fn new() -> Self {
        let temp_dir = tempfile::tempdir().expect("create temp dir");
        // Ensure parent directory has 0700 permissions per spec
        std::fs::set_permissions(temp_dir.path(), std::fs::Permissions::from_mode(0o700))
            .expect("set 0700");

        let sock_path = temp_dir.path().join("ctl.sock");
        let state_file = temp_dir.path().join("submitter_state.json");
        let kill_file = temp_dir.path().join("LIVE_STOP");
        let journal_path = temp_dir.path().join("presend_intent.bin");
        let events_path = temp_dir.path().join("events.jsonl");

        Self {
            _temp_dir: temp_dir,
            sock_path,
            state_file,
            kill_file,
            journal_path,
            events_path,
        }
    }
}

/// Helper to create a Gate and Server with injected mock clock.
fn setup_system_with_journal(
    env: &TestEnv,
    clock: Arc<MockClock>,
    initial_nonce: u64,
) -> (Arc<PresendJournal>, Arc<Gate>, ControlPlaneServer) {
    let state_flock = StateFlock::acquire(&env.state_file);
    assert!(state_flock.is_held(), "state flock must be held");

    let kill_checker = KillFileChecker::new(env.kill_file.clone());
    let journal = Arc::new(PresendJournal::open(&env.journal_path).expect("open journal"));
    let events = Arc::new(EventsLogger::open(&env.events_path).expect("open events"));
    let tracker = Arc::new(OutcomeTracker::new());

    let gate_config = GateConfig {
        mode: "live".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 2,
        max_head_age_ms: 300,
        initial_nonce,
        executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".to_string(),
        require_nonce_snapshot: true,
        nonce_ahead_grace_ns: 500_000_000,
        poller_stale_bound_ns: 2_000_000_000,
        poller_continuous_stale_halt_ns: 10_000_000_000,
    };

    let gate = Arc::new(Gate::new(
        clock.clone(),
        gate_config,
        state_flock,
        kill_checker,
        journal.clone(),
        events,
        tracker,
    ));

    let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        initial_nonce,
        0,
        clock.monotonic_now_ns(),
    ));
    gate.set_nonce_snapshot(snapshot);

    let server_config = ServerConfig {
        socket_path: env.sock_path.clone(),
        instance_id: "rh-hotpath-test-1".to_string(),
        version: "0.3".to_string(),
        mode: "live".to_string(),
        address: "0x1234567890abcdef1234567890abcdef12345678".to_string(),
        executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".to_string(),
        armed: true,
        trace_path: None,
    };

    let server =
        ControlPlaneServer::start(server_config, gate.clone(), clock).expect("start UDS server");

    // Wait a brief moment for server to bind
    std::thread::sleep(Duration::from_millis(20));

    (journal, gate, server)
}

fn setup_system(
    env: &TestEnv,
    clock: Arc<MockClock>,
    initial_nonce: u64,
) -> (Arc<Gate>, ControlPlaneServer) {
    let (_journal, gate, server) = setup_system_with_journal(env, clock, initial_nonce);
    (gate, server)
}

fn read_line_timeout(reader: &mut BufReader<UnixStream>, timeout_ms: u64) -> String {
    let mut line = String::new();
    let start = Instant::now();
    loop {
        line.clear();
        match reader.read_line(&mut line) {
            Ok(0) => panic!("unexpected EOF"),
            Ok(_) => return line,
            Err(ref e)
                if e.kind() == std::io::ErrorKind::WouldBlock
                    || e.kind() == std::io::ErrorKind::TimedOut =>
            {
                if start.elapsed().as_millis() > timeout_ms as u128 {
                    panic!("read_line timed out after {} ms", timeout_ms);
                }
                std::thread::sleep(Duration::from_millis(5));
            }
            Err(e) => panic!("read_line error: {}", e),
        }
    }
}

// ============================================================================
// 1. Full Protocol Flow Test:
//    hello -> grant -> orders -> outcome -> ack -> next order
// ============================================================================
#[test]
fn test_full_protocol_flow() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_700_000_000_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    // Fake Python client connects
    let stream = UnixStream::connect(&env.sock_path).expect("connect to UDS");
    stream
        .set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();
    let mut reader = BufReader::new(stream.try_clone().unwrap());
    let mut writer = stream;

    // 1. Client receives `hello` message
    let hello_line = read_line_timeout(&mut reader, 1000);
    let hello_val: serde_json::Value = serde_json::from_str(&hello_line).expect("parse hello");
    assert_eq!(hello_val["type"], "hello");
    assert_eq!(hello_val["mode"], "live");
    assert_eq!(hello_val["state_flock_held"], true);
    assert_eq!(hello_val["armed"], true);
    assert_eq!(hello_val["local_nonce"], 100);

    // 2. Client sends `grant_lease`
    let grant = serde_json::json!({
        "type": "grant_lease",
        "seq": 1,
        "ts_ms": 1_700_000_000_010u64,
        "lease_id": "lease-flow-1",
        "max_orders": 3,
        "max_spend_wei": 6_000_000_000_000_000u64,
        "max_gas_wei_per_order": 2_000_000_000_000_000u64,
        "ttl_s": 60,
        "nonce_expected": 100
    });
    writeln!(writer, "{}", grant).unwrap();
    writer.flush().unwrap();

    // 3. Client receives `lease_ack`
    let ack_line = read_line_timeout(&mut reader, 1000);
    let ack_val: serde_json::Value = serde_json::from_str(&ack_line).expect("parse lease_ack");
    assert_eq!(ack_val["type"], "lease_ack");
    assert_eq!(ack_val["lease_id"], "lease-flow-1");
    assert_eq!(ack_val["orders_left"], 3);

    // 4. Client sends heartbeat
    let hb = serde_json::json!({
        "type": "heartbeat",
        "seq": 2,
        "ts_ms": 1_700_000_000_020u64,
        "governor_ok": true,
        "daily_remaining_wei": 5_000_000_000_000_000u64,
        "lease_id": "lease-flow-1",
        "lease_ttl_refreshed": false
    });
    writeln!(writer, "{}", hb).unwrap();
    writer.flush().unwrap();
    std::thread::sleep(Duration::from_millis(30));

    // 5. Hot thread checks & reserves Order 1
    let order1 = CheckOrder {
        order_id: "ord-001".to_string(),
        quote_block: 500,
        head_block: 500,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 2_000_000_000_000_000,
    };
    let mut permit1 = gate.check_and_reserve(&order1).expect("reserve order1");
    let sent1 = gate
        .commit_sent(&mut permit1, "0xhash1".to_string(), 1500)
        .expect("commit order1");
    assert_eq!(sent1.order_id, "ord-001");
    assert_eq!(sent1.nonce, 100);

    // 6. Client receives `order_sent`
    let sent_line = read_line_timeout(&mut reader, 1000);
    let sent_val: serde_json::Value = serde_json::from_str(&sent_line).expect("parse order_sent");
    assert_eq!(sent_val["type"], "order_sent");
    assert_eq!(sent_val["order_id"], "ord-001");
    assert_eq!(sent_val["tx_hash"], "0xhash1");

    // 7. Node / tracker reports outcome
    gate.report_outcome(
        "ord-001",
        OutcomeResult::Success,
        1_200_000_000_000_000,
        Some(501),
        Some(1),
        vec![TokenDelta::new(
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
            "50",
        )],
    )
    .expect("report outcome");

    // 8. Client receives `order_outcome`
    let outcome_line = read_line_timeout(&mut reader, 1000);
    let outcome_val: serde_json::Value =
        serde_json::from_str(&outcome_line).expect("parse order_outcome");
    assert_eq!(outcome_val["type"], "order_outcome");
    assert_eq!(outcome_val["order_id"], "ord-001");
    assert_eq!(outcome_val["tx_hash"], "0xhash1");
    assert_eq!(outcome_val["result"], "success");
    let deltas = outcome_val["token_deltas"].as_array().expect("array deltas");
    assert_eq!(deltas.len(), 1);
    assert_eq!(deltas[0]["token"], "0x0bd7d308f8e1639fab988df18a8011f41eacad73");
    assert_eq!(deltas[0]["holder"], "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef");
    assert_eq!(deltas[0]["amount"], "50");

    // 9. Hot thread tries Order 2 BEFORE outcome_ack: MUST be refused!
    gate.set_nonce_snapshot(Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        101,
        0,
        clock.monotonic_now_ns(),
    )));
    let order2 = CheckOrder {
        order_id: "ord-002".to_string(),
        quote_block: 501,
        head_block: 501,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 101,
        worst_case_wei: 2_000_000_000_000_000,
    };
    let refusal = gate.check_and_reserve(&order2).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::PreviousOutcomeAckPending);

    // 10. Client sends `outcome_ack`
    let ack_msg = serde_json::json!({
        "type": "outcome_ack",
        "seq": 3,
        "ts_ms": 1_700_000_000_050u64,
        "order_id": "ord-001",
        "governor_ok": true,
        "lease_remaining_orders": 2,
        "lease_remaining_wei": 4_800_000_000_000_000u64
    });
    writeln!(writer, "{}", ack_msg).unwrap();
    writer.flush().unwrap();
    std::thread::sleep(Duration::from_millis(30));

    // 11. Now Order 2 succeeds!
    let mut permit2 = gate.check_and_reserve(&order2).expect("reserve order2");
    let sent2 = gate
        .commit_sent(&mut permit2, "0xhash2".to_string(), 1200)
        .expect("commit order2");
    assert_eq!(sent2.order_id, "ord-002");
    assert_eq!(sent2.nonce, 101);

    server.shutdown();
}

// ============================================================================
// 2. Individual Fail-Closed Tests
// ============================================================================

#[test]
fn test_fail_closed_lease_expiry() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    let grant = GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-exp".to_string(),
        max_orders: 3,
        max_spend_wei: 6_000_000_000,
        max_gas_wei_per_order: 2_000_000_000,
        ttl_s: 60,
        nonce_expected: 100,
    };
    gate.grant_lease(&grant).unwrap();

    let hb = Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 6_000_000_000,
        lease_id: Some("lease-exp".to_string()),
        lease_ttl_refreshed: false,
    };
    gate.process_heartbeat(&hb);

    let mut order = CheckOrder {
        order_id: "ord-exp".to_string(),
        quote_block: 10,
        head_block: 10,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000_000_000,
    };

    // Valid before expiry
    let permit = gate.check_and_reserve(&order).expect("valid before expiry");
    drop(permit);

    // Advance clock past 60s
    clock.advance_ms(60_001);
    // Provide fresh heartbeat so heartbeat doesn't trigger first
    gate.process_heartbeat(&hb);

    order.now_unix = (clock.wall_now_ms() as f64) / 1000.0;
    let refusal = gate.check_and_reserve(&order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::LeaseExpired);

    server.shutdown();
}

#[test]
fn test_fail_closed_heartbeat_timeout_at_3001ms() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    let grant = GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-hb".to_string(),
        max_orders: 3,
        max_spend_wei: 6_000_000_000,
        max_gas_wei_per_order: 2_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    };
    gate.grant_lease(&grant).unwrap();

    let hb = Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 6_000_000_000,
        lease_id: Some("lease-hb".to_string()),
        lease_ttl_refreshed: false,
    };
    gate.process_heartbeat(&hb);

    let mut order = CheckOrder {
        order_id: "ord-hb".to_string(),
        quote_block: 10,
        head_block: 10,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000_000_000,
    };

    // At 2,999 ms: heartbeat still valid
    clock.advance_ms(2_999);
    gate.set_nonce_snapshot(Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        100,
        0,
        clock.monotonic_now_ns(),
    )));
    order.now_unix = (clock.wall_now_ms() as f64) / 1000.0;
    let permit = gate.check_and_reserve(&order).expect("valid at 2999ms");
    drop(permit);

    // Advance 2 ms more -> total 3,001 ms elapsed since heartbeat: MUST FAIL
    clock.advance_ms(2);
    order.now_unix = (clock.wall_now_ms() as f64) / 1000.0;
    let refusal = gate.check_and_reserve(&order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::HeartbeatTimeout);

    // New heartbeat restores operation
    gate.process_heartbeat(&hb);
    gate.set_nonce_snapshot(Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        100,
        0,
        clock.monotonic_now_ns(),
    )));
    let permit = gate.check_and_reserve(&order).expect("valid after heartbeat restored");
    drop(permit);

    server.shutdown();
}

#[test]
fn test_fail_closed_kill_file_appears() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    let grant = GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-kf".to_string(),
        max_orders: 3,
        max_spend_wei: 6_000_000_000,
        max_gas_wei_per_order: 2_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    };
    gate.grant_lease(&grant).unwrap();
    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 6_000_000_000,
        lease_id: Some("lease-kf".to_string()),
        lease_ttl_refreshed: false,
    });

    let order = CheckOrder {
        order_id: "ord-kf".to_string(),
        quote_block: 10,
        head_block: 10,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000_000_000,
    };

    // Order passes before kill file
    let permit = gate.check_and_reserve(&order).unwrap();
    drop(permit);

    // Create LIVE_STOP file
    std::fs::write(&env.kill_file, b"STOP").unwrap();

    // Next check synchronously detects LIVE_STOP and refuses
    let refusal = gate.check_and_reserve(&order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::KillFilePresent);

    // Remove kill file -> passes again
    std::fs::remove_file(&env.kill_file).unwrap();
    let permit = gate.check_and_reserve(&order).unwrap();
    drop(permit);

    server.shutdown();
}

#[test]
fn test_fail_closed_flock_held_by_another_process() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));

    // Acquire lock first simulating another process holding it
    let existing_flock = StateFlock::acquire(&env.state_file);
    assert!(existing_flock.is_held());

    // Try to start gate with another StateFlock on the same file
    let second_flock = StateFlock::acquire(&env.state_file);
    assert!(!second_flock.is_held(), "second flock must fail acquisition");

    let kill_checker = KillFileChecker::new(env.kill_file.clone());
    let journal = Arc::new(PresendJournal::open(&env.journal_path).unwrap());
    let events = Arc::new(EventsLogger::open(&env.events_path).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());

    let gate = Gate::new(
        clock.clone(),
        GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 2,
            max_head_age_ms: 300,
            initial_nonce: 100,
            executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".to_string(),
            require_nonce_snapshot: false,
            nonce_ahead_grace_ns: 500_000_000,
            poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        },
        second_flock,
        kill_checker,
        journal,
        events,
        tracker,
    );

    assert!(!gate.is_state_flock_held());

    let order = CheckOrder {
        order_id: "ord-flock".to_string(),
        quote_block: 10,
        head_block: 10,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };

    let refusal = gate.check_and_reserve(&order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::StateFlockNotHeld);
}

#[test]
fn test_fail_closed_nonce_mismatch() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-nonce".to_string(),
        max_orders: 3,
        max_spend_wei: 6_000_000_000,
        max_gas_wei_per_order: 2_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    })
    .unwrap();

    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 6_000_000_000,
        lease_id: Some("lease-nonce".to_string()),
        lease_ttl_refreshed: false,
    });

    // Order with mismatched nonce (101 instead of expected 100)
    let order = CheckOrder {
        order_id: "ord-nonce-bad".to_string(),
        quote_block: 10,
        head_block: 10,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 101,
        worst_case_wei: 1_000,
    };

    let refusal = gate.check_and_reserve(&order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::NonceMismatch);

    // Gate must now be latched into halted state
    assert!(gate.is_halted());

    // Even with nonce 100, future orders must fail HALTED
    let order_fixed = CheckOrder {
        order_id: "ord-nonce-fixed".to_string(),
        quote_block: 10,
        head_block: 10,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };
    let refusal2 = gate.check_and_reserve(&order_fixed).unwrap_err();
    assert_eq!(refusal2.reason, RefusalReason::Halted);

    server.shutdown();
}

#[test]
fn test_fail_closed_stale_quote() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-stale".to_string(),
        max_orders: 3,
        max_spend_wei: 6_000_000_000,
        max_gas_wei_per_order: 2_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    })
    .unwrap();

    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 6_000_000_000,
        lease_id: Some("lease-stale".to_string()),
        lease_ttl_refreshed: false,
    });

    // max_quote_lag_blocks = 2.
    // head = 100 -> min_valid = 100 - 2 = 98.
    // quote_block = 97 -> stale!
    let stale_order = CheckOrder {
        order_id: "ord-stale".to_string(),
        quote_block: 97,
        head_block: 100,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };

    let refusal = gate.check_and_reserve(&stale_order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::StaleQuoteBlock);

    // Fresh quote_block = 98 -> succeeds!
    let fresh_order = CheckOrder {
        order_id: "ord-fresh".to_string(),
        quote_block: 98,
        head_block: 100,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };
    let permit = gate.check_and_reserve(&fresh_order).unwrap();
    drop(permit);

    server.shutdown();
}

#[test]
fn test_fail_closed_spend_insufficient() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-spend".to_string(),
        max_orders: 3,
        max_spend_wei: 1_000_000_000,
        max_gas_wei_per_order: 1_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    })
    .unwrap();

    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000,
        lease_id: Some("lease-spend".to_string()),
        lease_ttl_refreshed: false,
    });

    // Order demands 2_000_000_000 wei > lease remaining 1_000_000_000
    let big_order = CheckOrder {
        order_id: "ord-big".to_string(),
        quote_block: 10,
        head_block: 10,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 2_000_000_000,
    };

    let refusal = gate.check_and_reserve(&big_order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::SpendInsufficient);

    server.shutdown();
}

#[test]
fn test_single_client_second_rejected() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));
    let (_gate, server) = setup_system(&env, clock, 100);

    // Client 1 connects
    let stream1 = UnixStream::connect(&env.sock_path).expect("client 1 connect");
    let mut reader1 = BufReader::new(stream1.try_clone().unwrap());

    // Client 1 receives hello
    let hello = read_line_timeout(&mut reader1, 1000);
    assert!(hello.contains("\"type\":\"hello\""));

    // Client 2 connects while client 1 is active
    let stream2 = UnixStream::connect(&env.sock_path).expect("client 2 connect");
    let mut reader2 = BufReader::new(stream2);
    let mut line2 = String::new();
    let res = reader2.read_line(&mut line2);

    // Second client connection must be closed / dropped immediately (EOF = 0 bytes)
    assert!(res.is_ok());
    assert_eq!(res.unwrap(), 0, "client 2 must receive EOF immediately");

    server.shutdown();
}

#[test]
fn test_strict_parsing_malformed_and_unknown() {
    // 1. Unknown type -> returns Ok(None) (ignored)
    let unknown_type = r#"{"type":"unknown_future_message","seq":1,"ts_ms":1000}"#;
    assert_eq!(parse_inbound_line(unknown_type), Ok(None));

    // 2. Unknown field in grant_lease -> returns Ok(None) (ignored)
    let unknown_field = r#"{"type":"grant_lease","seq":1,"ts_ms":1000,"lease_id":"L1","max_orders":3,"max_spend_wei":1000,"max_gas_wei_per_order":100,"ttl_s":60,"nonce_expected":10,"extra_unrecognized_field":123}"#;
    assert_eq!(parse_inbound_line(unknown_field), Ok(None));

    // 3. Malformed number -> rejected Err
    let malformed_num = r#"{"type":"grant_lease","seq":"invalid_number","ts_ms":1000,"lease_id":"L1","max_orders":3,"max_spend_wei":1000,"max_gas_wei_per_order":100,"ttl_s":60,"nonce_expected":10}"#;
    assert!(parse_inbound_line(malformed_num).is_err());

    // 4. max_orders > 3 -> rejected Err
    let max_orders_exceeded = r#"{"type":"grant_lease","seq":1,"ts_ms":1000,"lease_id":"L1","max_orders":4,"max_spend_wei":1000,"max_gas_wei_per_order":100,"ttl_s":60,"nonce_expected":10}"#;
    assert!(parse_inbound_line(max_orders_exceeded).is_err());
}

#[test]
fn test_journal_crash_recovery_torn_tail_refused() {
    let env = TestEnv::new();

    // 1. First run: write order1 intent + outcome, and order2 intent
    {
        let journal = PresendJournal::open(&env.journal_path).expect("open journal");

        let order1 = OrderSent {
            msg_type: "order_sent".to_string(),
            seq: 1,
            ts_ms: 1000,
            order_id: "ord-rec-1".to_string(),
            lease_id: "L1".to_string(),
            nonce: 10,
            tx_hash: "0x111".to_string(),
            worst_case_wei: 1_000,
            quote_block: 10,
            head_block_at_send: 10,
            journal_seq: 1,
            t_int_ns: 500,
            classification: None,
        };
        journal.append_intent(&order1).unwrap();
        journal.append_outcome("ord-rec-1", "success", 800).unwrap();

        let order2 = OrderSent {
            msg_type: "order_sent".to_string(),
            seq: 2,
            ts_ms: 1001,
            order_id: "ord-rec-2".to_string(),
            lease_id: "L1".to_string(),
            nonce: 11,
            tx_hash: "0x222".to_string(),
            worst_case_wei: 2_000,
            quote_block: 11,
            head_block_at_send: 11,
            journal_seq: 2,
            t_int_ns: 600,
            classification: None,
        };
        journal.append_intent(&order2).unwrap();
    }

    // 2. Simulate mid-write crash on order 3: write partial torn bytes at tail (offset 1536)
    let torn_bytes = b"RHPJ\x01\x01\x00\x00\x00\x05\xaa\xbb\xcc";
    {
        use std::os::unix::fs::FileExt;
        let file = std::fs::OpenOptions::new()
            .write(true)
            .open(&env.journal_path)
            .unwrap();
        // Write torn tail: magic + 10 partial bytes (less than 24 byte header) at next slot position
        file.write_all_at(torn_bytes, 1536).unwrap();
        file.sync_data().unwrap();
    }

    // 3. Crash recovery on startup: live-host ruling: NO TORN-TAIL EXCEPTION.
    // Opening torn/truncated journal must REFUSE recovery and HALT (JournalCorrupt).
    {
        use std::os::unix::fs::FileExt;
        let res = PresendJournal::open(&env.journal_path);
        assert!(
            matches!(res, Err(CtlError::JournalCorrupt(_))),
            "open must fail with JournalCorrupt on torn tail, got: {:?}",
            res.err()
        );

        // Verify the torn bytes at 1536 were NEVER zeroed or overwritten
        let file = std::fs::OpenOptions::new()
            .read(true)
            .open(&env.journal_path)
            .unwrap();
        let mut read_buf = [0u8; 13];
        file.read_exact_at(&mut read_buf, 1536).unwrap();
        assert_eq!(&read_buf, torn_bytes, "Torn bytes must be preserved, never zeroed");
    }
}

#[test]
fn test_tracker_30s_timeout_expired_unknown() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-to".to_string(),
        max_orders: 3,
        max_spend_wei: 6_000_000_000,
        max_gas_wei_per_order: 2_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    })
    .unwrap();

    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 6_000_000_000,
        lease_id: Some("lease-to".to_string()),
        lease_ttl_refreshed: false,
    });

    let order = CheckOrder {
        order_id: "ord-timeout".to_string(),
        quote_block: 10,
        head_block: 10,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000_000_000,
    };

    let mut permit = gate.check_and_reserve(&order).unwrap();
    gate.commit_sent(&mut permit, "0xtx".to_string(), 1000).unwrap();

    // At 29.999 s, no timeout yet
    clock.advance_ms(29_999);
    let outcome = gate.poll_timeouts().unwrap();
    assert!(outcome.is_none());

    // At 30.001 s, timeout triggered -> expired_unknown
    clock.advance_ms(2);
    let outcome = gate.poll_timeouts().unwrap();
    assert!(outcome.is_some());
    let o = outcome.unwrap();
    assert_eq!(o.order_id, "ord-timeout");
    assert_eq!(o.result, OutcomeResult::ExpiredUnknown);

    server.shutdown();
}

#[test]
fn test_gate_latency_micro_benchmark() {
    let env = TestEnv::new();
    let clock = Arc::new(rh_ctl::clock::SystemClock::new());
    let state_flock = StateFlock::acquire(&env.state_file);
    let kill_checker = KillFileChecker::new(env.kill_file.clone());
    let journal = Arc::new(PresendJournal::open(&env.journal_path).unwrap());
    let events = Arc::new(EventsLogger::open(&env.events_path).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());

    let gate = Gate::new(
        clock.clone(),
        GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 2,
            max_head_age_ms: 300,
            initial_nonce: 100,
            executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".to_string(),
            require_nonce_snapshot: true,
            nonce_ahead_grace_ns: 500_000_000,
            poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        },
        state_flock,
        kill_checker,
        journal,
        events,
        tracker,
    );
    let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        100,
        0,
        clock.monotonic_now_ns(),
    ));
    gate.set_nonce_snapshot(snapshot);

    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-bench".to_string(),
        max_orders: 3,
        max_spend_wei: 10_000_000_000_000_000, // <= ABSOLUTE_MAX_SPEND_WEI (1e16)
        max_gas_wei_per_order: 10_000_000_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    })
    .unwrap();

    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 100_000_000_000_000_000,
        lease_id: Some("lease-bench".to_string()),
        lease_ttl_refreshed: false,
    });

    let order = CheckOrder {
        order_id: "bench-order".to_string(),
        quote_block: 5000,
        head_block: 5000,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000_000_000,
    };

    // Warm-up
    for _ in 0..1_000 {
        if let Ok(permit) = gate.check_and_reserve(&order) {
            drop(permit);
        }
    }

    // Benchmark 10,000 runs
    const N: usize = 10_000;
    let mut latencies_ns = Vec::with_capacity(N);
    for _ in 0..N {
        let t0 = Instant::now();
        let res = gate.check_and_reserve(&order);
        let dur = t0.elapsed().as_nanos() as u64;
        latencies_ns.push(dur);
        if let Ok(permit) = res {
            drop(permit);
        }
    }

    latencies_ns.sort_unstable();
    let n = latencies_ns.len();
    let p50 = latencies_ns[n * 50 / 100];
    let p90 = latencies_ns[n * 90 / 100];
    let p99 = latencies_ns[n * 99 / 100];

    println!(
        "\n--- Integration Test Gate Latency (n = {}): p50 = {} ns, p90 = {} ns, p99 = {} ns ---",
        n, p50, p90, p99
    );

    // Dynamic anti-fabrication assertion: report numbers only, avoid false alarms under concurrency
    assert!(n >= 30, "sample size must not be degenerate");
    assert!(p50 > 0, "p50 latency must be non-zero");
}

#[test]
fn test_idle_lease_ack_cadence_with_injected_clock() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_700_000_000_000));
    let (_gate, server) = setup_system(&env, clock.clone(), 100);

    // Python client connects
    let stream = UnixStream::connect(&env.sock_path).expect("connect to UDS");
    stream.set_read_timeout(Some(Duration::from_millis(50))).unwrap();
    let mut reader = BufReader::new(stream.try_clone().unwrap());
    let mut writer = stream;

    // 1. Receive hello
    let hello_line = read_line_timeout(&mut reader, 1000);
    assert!(hello_line.contains("\"type\":\"hello\""));

    // 2. Client is idle without lease.
    // Advance clock by 900 ms -> should NOT send lease_ack yet (< 1000 ms)
    clock.advance_ms(900);
    let mut buf = String::new();
    let res = reader.read_line(&mut buf);
    assert!(res.is_err(), "no idle lease_ack before 1000 ms");

    // Advance clock by remaining 100 ms (total 1000 ms = 1 s ± 100 ms)
    clock.advance_ms(100);
    let idle_ack_line = read_line_timeout(&mut reader, 1000);
    let idle_ack: serde_json::Value = serde_json::from_str(&idle_ack_line).expect("parse idle ack");
    assert_eq!(idle_ack["type"], "lease_ack");
    assert!(idle_ack["lease_id"].is_null(), "unleased idle ack must have lease_id=null");
    assert_eq!(idle_ack["orders_left"], 0);
    assert_eq!(idle_ack["spend_left_wei"], 0);

    // 3. Grant a lease
    let grant = serde_json::json!({
        "type": "grant_lease",
        "seq": 1,
        "ts_ms": 1_700_000_001_000u64,
        "lease_id": "lease-cadence-test",
        "max_orders": 3,
        "max_spend_wei": 6_000_000_000_000_000u64,
        "max_gas_wei_per_order": 2_000_000_000_000_000u64,
        "ttl_s": 60,
        "nonce_expected": 100
    });
    writeln!(writer, "{}", grant).unwrap();
    writer.flush().unwrap();

    // 4. Receives immediate lease_ack from grant
    let grant_ack_line = read_line_timeout(&mut reader, 1000);
    let grant_ack: serde_json::Value = serde_json::from_str(&grant_ack_line).expect("parse grant ack");
    assert_eq!(grant_ack["type"], "lease_ack");
    assert_eq!(grant_ack["lease_id"], "lease-cadence-test");
    assert_eq!(grant_ack["orders_left"], 3);

    // 5. Idle while holding active lease.
    // Advance clock by 1000 ms
    clock.advance_ms(1000);
    let leased_idle_line = read_line_timeout(&mut reader, 1000);
    let leased_idle_ack: serde_json::Value = serde_json::from_str(&leased_idle_line).expect("parse leased idle ack");
    assert_eq!(leased_idle_ack["type"], "lease_ack");
    assert_eq!(leased_idle_ack["lease_id"], "lease-cadence-test");
    assert_eq!(leased_idle_ack["orders_left"], 3);
    assert_eq!(leased_idle_ack["spend_left_wei"], 6_000_000_000_000_000u64);

    // 6. Another 1000 ms passes -> another heartbeat
    clock.advance_ms(1000);
    let leased_idle_line2 = read_line_timeout(&mut reader, 1000);
    let leased_idle_ack2: serde_json::Value = serde_json::from_str(&leased_idle_line2).expect("parse second leased idle ack");
    assert_eq!(leased_idle_ack2["type"], "lease_ack");
    assert_eq!(leased_idle_ack2["lease_id"], "lease-cadence-test");

    server.shutdown();
}

#[test]
fn test_trace_logging_to_file_permissions_0600() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_700_000_000_000));
    let trace_path = env._temp_dir.path().join("ctl_trace.jsonl");

    let state_flock = StateFlock::acquire(&env.state_file);
    let kill_checker = KillFileChecker::new(env.kill_file.clone());
    let journal = Arc::new(PresendJournal::open(&env.journal_path).unwrap());
    let events = Arc::new(EventsLogger::open(&env.events_path).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());

    let gate_config = GateConfig {
        mode: "live".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 2,
        max_head_age_ms: 300,
        initial_nonce: 100,
        executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".to_string(),
        require_nonce_snapshot: false,
        nonce_ahead_grace_ns: 500_000_000,
        poller_stale_bound_ns: 2_000_000_000,
        poller_continuous_stale_halt_ns: 10_000_000_000,
    };

    let gate = Arc::new(Gate::new(
        clock.clone(),
        gate_config,
        state_flock,
        kill_checker,
        journal,
        events,
        tracker,
    ));

    let server_config = ServerConfig {
        socket_path: env.sock_path.clone(),
        instance_id: "rh-hotpath-test-trace".to_string(),
        version: "0.3".to_string(),
        mode: "live".to_string(),
        address: "0x1234567890abcdef1234567890abcdef12345678".to_string(),
        executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".to_string(),
        armed: true,
        trace_path: Some(trace_path.clone()),
    };

    let server = ControlPlaneServer::start(server_config, gate, clock).unwrap();
    std::thread::sleep(Duration::from_millis(20));

    // Connect and send a grant_lease
    let stream = UnixStream::connect(&env.sock_path).unwrap();
    let mut reader = BufReader::new(stream.try_clone().unwrap());
    let mut writer = stream;

    // Read hello
    let _ = read_line_timeout(&mut reader, 1000);

    // Send grant_lease
    let grant = serde_json::json!({
        "type": "grant_lease",
        "seq": 1,
        "ts_ms": 1_700_000_000_010u64,
        "lease_id": "trace-lease",
        "max_orders": 3,
        "max_spend_wei": 6_000_000_000_000_000u64,
        "max_gas_wei_per_order": 2_000_000_000_000_000u64,
        "ttl_s": 60,
        "nonce_expected": 100
    });
    writeln!(writer, "{}", grant).unwrap();
    writer.flush().unwrap();

    // Read lease_ack
    let _ = read_line_timeout(&mut reader, 1000);

    // Give writer thread time to flush
    std::thread::sleep(Duration::from_millis(50));

    // Check ctl_trace.jsonl permissions: MUST BE 0600
    let meta = std::fs::metadata(&trace_path).expect("trace file metadata");
    let mode = meta.permissions().mode() & 0o777;
    assert_eq!(mode, 0o600, "ctl_trace.jsonl permissions 0{:o} != 0600", mode);

    // Read trace lines
    let content = std::fs::read_to_string(&trace_path).unwrap();
    let lines: Vec<&str> = content.lines().filter(|l| !l.trim().is_empty()).collect();
    assert!(lines.len() >= 3, "expected at least hello(tx), grant_lease(rx), lease_ack(tx)");

    let tx_hello: serde_json::Value = serde_json::from_str(lines[0]).unwrap();
    assert_eq!(tx_hello["direction"], "tx");
    assert_eq!(tx_hello["msg"]["type"], "hello");

    let rx_grant: serde_json::Value = serde_json::from_str(lines[1]).unwrap();
    assert_eq!(rx_grant["direction"], "rx");
    assert_eq!(rx_grant["msg"]["type"], "grant_lease");

    let tx_ack: serde_json::Value = serde_json::from_str(lines[2]).unwrap();
    assert_eq!(tx_ack["direction"], "tx");
    assert_eq!(tx_ack["msg"]["type"], "lease_ack");

    server.shutdown();
}

#[test]
fn test_m2_forged_now_unix_drift_refused() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(100_000)); // 100.0s
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 100_000,
        lease_id: "lease-m2-now".to_string(),
        max_orders: 3,
        max_spend_wei: 6_000_000_000,
        max_gas_wei_per_order: 2_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    }).unwrap();
    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 100_000,
        governor_ok: true,
        daily_remaining_wei: 6_000_000_000,
        lease_id: Some("lease-m2-now".to_string()),
        lease_ttl_refreshed: false,
    });

    // Valid: |100.5 - 100.0| = 0.5 <= 2.0s
    let valid_order = CheckOrder {
        order_id: "ord-valid-now".to_string(),
        quote_block: 50,
        head_block: 50,
        now_unix: 100.5,
        nonce: 100,
        worst_case_wei: 1_000,
    };
    let permit = gate.check_and_reserve(&valid_order).expect("valid now_unix within 2s");
    drop(permit);

    // Forged past: |95.0 - 100.0| = 5.0 > 2.0s -> WallTimeDrift
    let past_order = CheckOrder {
        order_id: "ord-past-now".to_string(),
        quote_block: 50,
        head_block: 50,
        now_unix: 95.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };
    let refusal = gate.check_and_reserve(&past_order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::WallTimeDrift);

    // Forged future: |105.0 - 100.0| = 5.0 > 2.0s -> WallTimeDrift
    let future_order = CheckOrder {
        order_id: "ord-future-now".to_string(),
        quote_block: 50,
        head_block: 50,
        now_unix: 105.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };
    let refusal = gate.check_and_reserve(&future_order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::WallTimeDrift);

    server.shutdown();
}

#[test]
fn test_m2_forged_head_block_mismatch_and_monotonicity_refused() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(100_000));
    let block_clock = Arc::new(rh_ctl::clock::MockBlockClock::new(1000));
    let state_flock = StateFlock::acquire(&env.state_file);
    let kill_checker = KillFileChecker::new(env.kill_file.clone());
    let journal = Arc::new(PresendJournal::open(&env.journal_path).unwrap());
    let events = Arc::new(EventsLogger::open(&env.events_path).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());

    let gate = Gate::new(
        clock.clone(),
        GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 10,
            max_head_age_ms: 300,
            initial_nonce: 100,
            executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".to_string(),
            require_nonce_snapshot: false,
            nonce_ahead_grace_ns: 500_000_000,
            poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        },
        state_flock,
        kill_checker,
        journal,
        events,
        tracker,
    ).with_block_clock(block_clock.clone());
    gate.set_nonce_snapshot(Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        100,
        0,
        clock.monotonic_now_ns(),
    )));

    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 100_000,
        lease_id: "lease-m2-head".to_string(),
        max_orders: 3,
        max_spend_wei: 6_000_000_000,
        max_gas_wei_per_order: 2_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    }).unwrap();
    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 100_000,
        governor_ok: true,
        daily_remaining_wei: 6_000_000_000,
        lease_id: Some("lease-m2-head".to_string()),
        lease_ttl_refreshed: false,
    });

    // Valid: order head matches block_clock (1000)
    let valid_order = CheckOrder {
        order_id: "ord-head-valid".to_string(),
        quote_block: 995,
        head_block: 1000,
        now_unix: 100.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };
    let permit = gate.check_and_reserve(&valid_order).expect("head matches");
    drop(permit);

    for (id, age, ws_up) in [
        ("ord-head-ws-down", Some(0), false),
        ("ord-head-never", None, true),
        ("ord-head-too-old", Some(301), true),
    ] {
        block_clock.set_head_status(age, ws_up);
        let order = CheckOrder { order_id: id.into(), ..valid_order.clone() };
        assert_eq!(gate.check_and_reserve(&order).unwrap_err().reason, RefusalReason::HeadStale);
    }
    block_clock.set_head_status(Some(300), true);
    let boundary = CheckOrder { order_id: "ord-head-boundary".into(), ..valid_order.clone() };
    drop(gate.check_and_reserve(&boundary).expect("age equal to max is accepted"));

    block_clock.set_head_status(Some(0), false);
    let recovering = CheckOrder { order_id: "ord-head-recovering".into(), ..valid_order.clone() };
    assert_eq!(gate.check_and_reserve(&recovering).unwrap_err().reason, RefusalReason::HeadStale);
    block_clock.set_head_status(Some(0), true);
    let recovered = CheckOrder { order_id: "ord-head-recovered".into(), ..valid_order.clone() };
    drop(gate.check_and_reserve(&recovered).expect("first received frame restores freshness"));
    assert_eq!(gate.refusal_count(RefusalReason::HeadStale), 4);
    block_clock.set_head_status(Some(0), true);
    let stale_quote = CheckOrder { order_id: "ord-stale-quote".into(), quote_block: 989, ..valid_order.clone() };
    assert_eq!(gate.check_and_reserve(&stale_quote).unwrap_err().reason, RefusalReason::StaleQuoteBlock);

    // Forged head: order head 1005 != block_clock 1000 -> HeadBlockMismatch
    let forged_order = CheckOrder {
        order_id: "ord-head-forged".to_string(),
        quote_block: 995,
        head_block: 1005,
        now_unix: 100.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };
    let refusal = gate.check_and_reserve(&forged_order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::HeadBlockMismatch);

    // Non-monotonic block clock: set head backwards from 1000 to 990 -> HeadNonMonotonic
    block_clock.set_head(990);
    let mono_order = CheckOrder {
        order_id: "ord-head-mono".to_string(),
        quote_block: 985,
        head_block: 990,
        now_unix: 100.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };
    let refusal = gate.check_and_reserve(&mono_order).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::HeadNonMonotonic);
}

#[test]
fn test_m5_refuse_order_stops_before_commit_and_zero_state_pollution() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(100_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 100_000,
        lease_id: "lease-m5".to_string(),
        max_orders: 3,
        max_spend_wei: 6_000_000_000,
        max_gas_wei_per_order: 2_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    }).unwrap();
    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 100_000,
        governor_ok: true,
        daily_remaining_wei: 6_000_000_000,
        lease_id: Some("lease-m5".to_string()),
        lease_ttl_refreshed: false,
    });

    let order = CheckOrder {
        order_id: "ord-m5-refuse".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: 100.0,
        nonce: 100,
        worst_case_wei: 1_000_000_000,
    };

    let permit = gate.check_and_reserve(&order).expect("reserve succeeds");
    let refused_msg = gate.refuse_order(permit, "refuse_mode").expect("refuse_order succeeds");

    assert_eq!(refused_msg.msg_type, "refused");
    assert_eq!(refused_msg.reason, "refuse_mode");
    assert_eq!(refused_msg.order_id, "ord-m5-refuse");

    // Assert zero state pollution:
    // 1. Nonce NOT incremented (remains 100)
    assert_eq!(gate.local_nonce(), 100);
    // 2. Lease NOT debited (idle lease_ack shows 3 orders, 6_000_000_000 spend)
    let idle_ack = gate.create_idle_lease_ack();
    assert_eq!(idle_ack.orders_left, 3);
    assert_eq!(idle_ack.spend_left_wei, 6_000_000_000);
    // 3. No outcome_ack pending
    assert!(!gate.is_outcome_ack_pending());
    // 4. In-flight is cleared (can reserve another order)
    let permit2 = gate.check_and_reserve(&order).expect("next order can reserve without in-flight block");
    drop(permit2);
    // 5. Presend journal has NO open orders
    let open_orders = gate.recover_open_orders_from_journal().unwrap();
    assert!(open_orders.is_empty(), "presend journal must have 0 open orders in refuse mode");

    server.shutdown();
}

#[test]
fn test_m6_resend_hello_after_revoke_lease() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(100_000));
    let (_gate, server) = setup_system(&env, clock.clone(), 100);

    let stream = UnixStream::connect(&env.sock_path).expect("connect to UDS");
    let mut reader = BufReader::new(stream.try_clone().unwrap());
    let mut writer = stream;

    // Initial hello received on connect
    let line1 = read_line_timeout(&mut reader, 1000);
    let val1: serde_json::Value = serde_json::from_str(&line1).unwrap();
    assert_eq!(val1["type"], "hello");
    assert_eq!(val1["version"], "0.3");

    // Client sends revoke_lease
    let rev = serde_json::json!({
        "type": "revoke_lease",
        "seq": 1,
        "ts_ms": 100_010,
        "lease_id": "L-test",
        "reason": "heartbeat_timeout_test"
    });
    writeln!(writer, "{}", rev).unwrap();
    writer.flush().unwrap();

    // M6+: Server must re-send hello message
    let line2 = read_line_timeout(&mut reader, 1000);
    let val2: serde_json::Value = serde_json::from_str(&line2).unwrap();
    assert_eq!(val2["type"], "hello", "expected new hello after revoke_lease");
    assert_eq!(val2["version"], "0.3");

    server.shutdown();
}

#[test]
fn test_m4b_revoke_hello_fail_closed_when_journal_corrupt() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(100_000));
    let (journal, gate, server) = setup_system_with_journal(&env, clock.clone(), 100);

    let stream = UnixStream::connect(&env.sock_path).expect("connect to UDS");
    let mut reader = BufReader::new(stream.try_clone().unwrap());
    let mut writer = stream;

    // Initial hello received on connect
    let line1 = read_line_timeout(&mut reader, 1000);
    let val1: serde_json::Value = serde_json::from_str(&line1).unwrap();
    assert_eq!(val1["type"], "hello");

    // Append an intent so an order exists and bumps the gate journal's change_epoch
    journal
        .append_intent(&dummy_open_order("rev-fail-1", 1))
        .unwrap();

    // Now corrupt the journal behind the gate's back
    {
        use std::os::unix::fs::FileExt;
        let file = std::fs::OpenOptions::new().write(true).open(&env.journal_path).unwrap();
        file.write_all_at(b"BAD_MAGIC_AT_ZERO_OFFSET\x00\x00RHPJ", 0).unwrap();
        file.sync_all().unwrap();
    }

    // Client sends revoke_lease
    let rev = serde_json::json!({
        "type": "revoke_lease",
        "seq": 1,
        "ts_ms": 100_010,
        "lease_id": "L-test",
        "reason": "heartbeat_timeout_test"
    });
    writeln!(writer, "{}", rev).unwrap();
    writer.flush().unwrap();

    // FAIL-CLOSED: Recovery fails -> server MUST NOT send a hello with empty orders.
    // Instead, the gate halts and the server broadcasts halted.
    let line2 = read_line_timeout(&mut reader, 2000);
    let val2: serde_json::Value = serde_json::from_str(&line2).unwrap();
    assert_ne!(
        val2["type"], "hello",
        "ANTI-FABRICATION (M4b): Server must NEVER send hello when journal recovery fails on revoke"
    );
    assert_eq!(val2["type"], "halted", "Server must send halted on recovery failure");
    assert!(gate.is_halted(), "Gate must be halted fail-closed");

    server.shutdown();
}

#[test]
fn test_m6_token_deltas_strict_validation() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(100_000));
    let state_flock = StateFlock::acquire(&env.state_file);
    let kill_checker = KillFileChecker::new(env.kill_file.clone());
    let journal = Arc::new(PresendJournal::open(&env.journal_path).unwrap());
    let events = Arc::new(EventsLogger::open(&env.events_path).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());

    let executor = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";
    let gate = Gate::new(
        clock.clone(),
        GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 10,
            max_head_age_ms: 300,
            initial_nonce: 100,
            executor: executor.to_string(),
            require_nonce_snapshot: false,
            nonce_ahead_grace_ns: 500_000_000,
            poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        },
        state_flock,
        kill_checker,
        journal,
        events,
        tracker,
    );

    // Invalid token (not 42 chars hex)
    let bad_token = vec![TokenDelta::new("0x123", executor, "100")];
    assert!(gate.report_outcome("ord-1", OutcomeResult::Success, 100, Some(1), Some(1), bad_token).is_err());

    // Invalid token address with 42 chars but non-hex characters (caught by TokenDelta::validate)
    let non_hex_token = vec![TokenDelta::new("0xZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ", executor, "100")];
    assert!(gate.report_outcome("ord-1", OutcomeResult::Success, 100, Some(1), Some(1), non_hex_token).is_err());

    // Invalid holder (does not match executor)
    let bad_holder = vec![TokenDelta::new("0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x0000000000000000000000000000000000000001", "100")];
    assert!(gate.report_outcome("ord-1", OutcomeResult::Success, 100, Some(1), Some(1), bad_holder).is_err());

    // Invalid amount (not signed decimal integer)
    let bad_amount = vec![TokenDelta::new("0x0bd7d308f8e1639fab988df18a8011f41eacad73", executor, "12.34")];
    assert!(gate.report_outcome("ord-1", OutcomeResult::Success, 100, Some(1), Some(1), bad_amount).is_err());
}

#[test]
fn test_m2_executor_strict_hex_and_non_zero_rejections() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(100_000));
    let state_flock = StateFlock::acquire(&env.state_file);
    let kill_checker = KillFileChecker::new(env.kill_file.clone());
    let journal = Arc::new(PresendJournal::open(&env.journal_path).unwrap());
    let events = Arc::new(EventsLogger::open(&env.events_path).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());

    let bad_executors = [
        "",
        "0x",
        "0x0",
        "0X0000000000000000000000000000000000000000",
        "0x0000000000000000000000000000000000000000",
        "0x123",
        "0xZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ",
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718",
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718DD",
        "742a5a4734c8fd002c7d0a4a6c868873cb34718d",
    ];

    for bad_exec in bad_executors {
        assert!(
            !Gate::is_valid_executor_address(bad_exec),
            "Executor {:?} must be considered invalid",
            bad_exec
        );
    }
    assert!(Gate::is_valid_executor_address("0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D"));

    let order = CheckOrder {
        order_id: "ord-test".to_string(),
        quote_block: 50,
        head_block: 50,
        now_unix: 100.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };

    let gate = Gate::new(
        clock.clone(),
        GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 10,
            max_head_age_ms: 300,
            initial_nonce: 100,
            executor: "0X0000000000000000000000000000000000000000".to_string(),
            require_nonce_snapshot: false,
            nonce_ahead_grace_ns: 500_000_000,
            poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        },
        state_flock,
        kill_checker,
        journal,
        events,
        tracker,
    );

    let res = gate.check_and_reserve(&order);
    match res {
        Err(refusal) => {
            assert_eq!(
                refusal.reason,
                RefusalReason::InvalidExecutor,
                "Executor 0X00... must be rejected as InvalidExecutor by Gate"
            );
        }
        Ok(_) => panic!("Bad executor must be rejected by Gate"),
    }
}

#[test]
fn test_m3_now_unix_zero_must_not_skip_drift_check() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(100_000)); // wall_now = 100.0s
    let state_flock = StateFlock::acquire(&env.state_file);
    let kill_checker = KillFileChecker::new(env.kill_file.clone());
    let journal = Arc::new(PresendJournal::open(&env.journal_path).unwrap());
    let events = Arc::new(EventsLogger::open(&env.events_path).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());

    let gate = Gate::new(
        clock.clone(),
        GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 10,
            max_head_age_ms: 300,
            initial_nonce: 100,
            executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
            require_nonce_snapshot: false,
            nonce_ahead_grace_ns: 500_000_000,
            poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        },
        state_flock,
        kill_checker,
        journal,
        events,
        tracker,
    );

    let zero_now_order = CheckOrder {
        order_id: "ord-zero-now".to_string(),
        quote_block: 50,
        head_block: 50,
        now_unix: 0.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };

    let res = gate.check_and_reserve(&zero_now_order);
    match res {
        Err(refusal) => {
            assert_eq!(
                refusal.reason,
                RefusalReason::WallTimeDrift,
                "now_unix=0.0 must be rejected with WallTimeDrift"
            );
        }
        Ok(_) => panic!("now_unix=0.0 must not be accepted"),
    }
}

#[test]
fn test_m4_server_wait_for_halted_flush_with_connected_client() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(100_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    let client = UnixStream::connect(&env.sock_path).expect("connect to ctl.sock");
    let mut reader = BufReader::new(client);

    // Consume hello message from server
    let hello_line = read_line_timeout(&mut reader, 1000);
    assert!(hello_line.contains("hello"));

    // Trigger halt on Gate
    gate.halt("test halt flush");

    // Server must flush halted message within timeout
    let flushed = server.wait_for_halted_flush(Duration::from_millis(500));
    assert!(flushed, "Halted message must be flushed to connected client within 500ms");

    // Client receives halted message
    let halted_line = read_line_timeout(&mut reader, 1000);
    assert!(halted_line.contains("halted"));
    assert!(halted_line.contains("test halt flush"));

    server.shutdown();
}


// ============================================================================
// M4 (v0.4 review): journal recovery failure must be fail-closed, never an empty hello.
// ============================================================================

/// Reads lines until EOF / timeout; returns every line received.
fn read_all_lines(reader: &mut BufReader<UnixStream>, timeout_ms: u64) -> Vec<String> {
    let mut out = Vec::new();
    let start = Instant::now();
    loop {
        let mut line = String::new();
        match reader.read_line(&mut line) {
            Ok(0) => return out,
            Ok(_) => out.push(line),
            Err(ref e)
                if e.kind() == std::io::ErrorKind::WouldBlock
                    || e.kind() == std::io::ErrorKind::TimedOut =>
            {
                if start.elapsed().as_millis() > timeout_ms as u128 {
                    return out;
                }
                std::thread::sleep(Duration::from_millis(5));
            }
            Err(_) => return out,
        }
    }
}

fn write_v1_intent_record(path: &std::path::Path, order: &OrderSent) {
    use std::os::unix::fs::OpenOptionsExt;
    let payload = serde_json::to_vec(order).unwrap();
    let mut ph = crc32fast::Hasher::new();
    ph.update(&payload);
    let mut header = [0u8; 24];
    header[0..4].copy_from_slice(b"RHPJ");
    header[4] = 1; // v1
    header[5] = 1; // intent
    header[8..12].copy_from_slice(&(payload.len() as u32).to_le_bytes());
    header[12..16].copy_from_slice(&ph.finalize().to_le_bytes());
    let mut hh = crc32fast::Hasher::new();
    hh.update(&header[0..16]);
    header[16..20].copy_from_slice(&hh.finalize().to_le_bytes());
    let mut f = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(path)
        .unwrap();
    f.write_all(&header).unwrap();
    f.write_all(&payload).unwrap();
    f.sync_all().unwrap();
}

fn dummy_open_order(id: &str, nonce: u64) -> OrderSent {
    OrderSent {
        msg_type: "order_sent".to_string(),
        seq: 1,
        ts_ms: 1000,
        order_id: id.to_string(),
        lease_id: "L1".to_string(),
        nonce,
        tx_hash: "0x111".to_string(),
        worst_case_wei: 1_000,
        quote_block: 10,
        head_block_at_send: 10,
        journal_seq: 1,
        t_int_ns: 500,
        classification: None,
    }
}

#[test]
fn test_m4_hello_reports_unfinished_v1_intent_in_open_orders() {
    let env = TestEnv::new();
    write_v1_intent_record(&env.journal_path, &dummy_open_order("v1-unfinished-hello", 42));
    let clock = Arc::new(MockClock::new(1_000));
    let (gate, server) = setup_system(&env, clock, 100);

    let stream = UnixStream::connect(&env.sock_path).expect("connect");
    stream.set_read_timeout(Some(Duration::from_millis(50))).unwrap();
    let mut reader = BufReader::new(stream.try_clone().unwrap());
    let hello: serde_json::Value =
        serde_json::from_str(&read_line_timeout(&mut reader, 2000)).expect("parse hello");
    assert_eq!(hello["type"], "hello");
    let open = hello["open_orders"].as_array().expect("open_orders array");
    assert_eq!(open.len(), 1, "hello.open_orders: {:?}", open);
    assert_eq!(open[0]["order_id"], "v1-unfinished-hello");
    assert_eq!(open[0]["nonce"], 42);
    assert!(!gate.is_halted());
    server.shutdown();
}

#[test]
fn test_m4_corrupt_journal_halts_and_refuses_handshake() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));
    let (gate, server) = setup_system(&env, clock, 100);

    // Corrupt the journal AFTER it was opened: invalid magic at offset 0 followed by a valid
    // magic later (so it is not a clean torn tail) -> JournalCorrupt on rescan.
    {
        use std::os::unix::fs::FileExt;
        let f = std::fs::OpenOptions::new().write(true).open(&env.journal_path).unwrap();
        f.write_all_at(b"XXXXXXXXRHPJ", 0).unwrap();
        f.sync_all().unwrap();
    }

    let stream = UnixStream::connect(&env.sock_path).expect("connect");
    stream.set_read_timeout(Some(Duration::from_millis(50))).unwrap();
    let mut reader = BufReader::new(stream.try_clone().unwrap());
    let lines = read_all_lines(&mut reader, 3000);

    assert!(
        !lines.iter().any(|l| l.contains("\"type\":\"hello\"")),
        "hello must NOT be sent (fail-open with empty open_orders): {:?}",
        lines
    );
    let halted_line = lines
        .iter()
        .find(|l| l.contains("\"type\":\"halted\""))
        .unwrap_or_else(|| panic!("client must receive halted, got {:?}", lines));
    let halted: serde_json::Value = serde_json::from_str(halted_line).unwrap();
    let reason = halted["reason"].as_str().unwrap();
    assert!(reason.starts_with("JOURNAL_RECOVERY_FAILED"), "reason={}", reason);
    assert!(gate.is_halted(), "gate must be latched halted");
    assert!(gate.halt_reason().unwrap().starts_with("JOURNAL_RECOVERY_FAILED"));
    server.shutdown();
}

#[test]
fn test_m4_open_orders_cached_no_rescan_without_state_change() {
    let env = TestEnv::new();
    let journal = PresendJournal::open(&env.journal_path).expect("open");
    journal.append_intent(&dummy_open_order("cache-1", 1)).unwrap();

    let first = journal.open_orders_cached().expect("first");
    assert_eq!(first.len(), 1);

    // Corrupt the file behind the journal's back. With no append since the snapshot, the cache
    // must be served WITHOUT a rescan (a rescan would now fail with JournalCorrupt).
    {
        use std::os::unix::fs::FileExt;
        let f = std::fs::OpenOptions::new().write(true).open(&env.journal_path).unwrap();
        f.write_all_at(b"XXXXXXXXRHPJ", 0).unwrap();
        f.sync_all().unwrap();
    }
    let epoch = journal.change_epoch();
    let second = journal.open_orders_cached().expect("served from cache, no rescan");
    assert_eq!(second.len(), 1, "cached snapshot unchanged");
    assert_eq!(journal.change_epoch(), epoch);

    // A state change (append) invalidates the cache -> next call rescans and now FAILS (never empty).
    let _ = journal.append_aborted("cache-1", "test");
    assert!(journal.change_epoch() > epoch, "append must bump the epoch");
    assert!(
        journal.open_orders_cached().is_err(),
        "after a state change the rescan must run and surface the corruption as Err, not an empty list"
    );
}

// ---------------------------------------------------------------------------
// F2: no-lease heartbeat (lease_id null / missing) must be parsed, not dropped.
// ---------------------------------------------------------------------------

fn hb_line(lease_field: &str) -> String {
    format!(
        "{{\"type\":\"heartbeat\",\"seq\":5,\"ts_ms\":1000,\"governor_ok\":true,\"daily_remaining_wei\":\"7\",{}\"lease_ttl_refreshed\":false}}",
        lease_field
    )
}

#[test]
fn test_f2_heartbeat_lease_id_null_parses_as_no_lease() {
    let parsed = parse_inbound_line(&hb_line("\"lease_id\":null,")).expect("must not be a parse error");
    match parsed {
        Some(InboundMessage::Heartbeat(hb)) => {
            assert_eq!(hb.lease_id, None);
            assert!(hb.governor_ok);
        }
        other => panic!("expected Heartbeat, got {:?}", other),
    }
}

#[test]
fn test_f2_heartbeat_lease_id_missing_parses_as_no_lease() {
    let parsed = parse_inbound_line(&hb_line("")).expect("must not be a parse error");
    match parsed {
        Some(InboundMessage::Heartbeat(hb)) => assert_eq!(hb.lease_id, None),
        other => panic!("expected Heartbeat, got {:?}", other),
    }
}

#[test]
fn test_f2_heartbeat_lease_id_string_and_wrong_type() {
    match parse_inbound_line(&hb_line("\"lease_id\":\"L9\",")).unwrap() {
        Some(InboundMessage::Heartbeat(hb)) => assert_eq!(hb.lease_id.as_deref(), Some("L9")),
        other => panic!("expected Heartbeat, got {:?}", other),
    }
    // A present, non-string, non-null lease_id is still malformed (rejected, not silently accepted).
    assert!(parse_inbound_line(&hb_line("\"lease_id\":5,")).is_err());
}

/// --halt-on-heartbeat-timeout (stop-path watcher) polls Gate::is_heartbeat_timed_out():
/// no-lease heartbeats keep the clock fresh (never trips) and tripping resumes when they stop.
#[test]
fn test_f2_no_lease_heartbeats_keep_timeout_from_tripping_and_stop_trips_it() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);

    let mut trips_while_beating = 0u32;
    for _ in 0..12 {
        // each beat comes from the wire parser: lease_id null
        match parse_inbound_line(&hb_line("\"lease_id\":null,")).unwrap() {
            Some(InboundMessage::Heartbeat(hb)) => gate.process_heartbeat(&hb),
            other => panic!("expected Heartbeat, got {:?}", other),
        }
        clock.advance_ms(1_000);
        if gate.is_heartbeat_timed_out() {
            trips_while_beating += 1;
        }
    }
    assert_eq!(trips_while_beating, 0, "no-lease heartbeats must keep the heartbeat clock fresh");

    // heartbeats stop: 2.9 s later still fine (1.0 s already elapsed since last beat), then trips past 3.0 s
    clock.advance_ms(1_900);
    assert!(!gate.is_heartbeat_timed_out(), "2.9 s since last beat must not trip");
    clock.advance_ms(200);
    assert!(gate.is_heartbeat_timed_out(), "3.1 s since last beat must trip");
    server.shutdown();
}

/// A no-lease heartbeat must not refresh the TTL of the active lease (associates no lease).
#[test]
fn test_f2_no_lease_heartbeat_does_not_refresh_lease_ttl() {
    let env = TestEnv::new();
    let clock = Arc::new(MockClock::new(1_000));
    let (gate, server) = setup_system(&env, clock.clone(), 100);
    let grant = GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-f2".to_string(),
        max_orders: 3,
        max_spend_wei: 6_000_000_000,
        max_gas_wei_per_order: 2_000_000_000,
        ttl_s: 10,
        nonce_expected: 100,
    };
    gate.grant_lease(&grant).unwrap();
    let expiry_before = gate.current_lease_expiry_ns();
    clock.advance_ms(2_000);
    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 1,
        lease_id: None,
        lease_ttl_refreshed: true,
    });
    assert_eq!(gate.current_lease_expiry_ns(), expiry_before, "no-lease beat must not extend TTL");
    // control: a matching beat does extend it
    gate.process_heartbeat(&Heartbeat {
        seq: 3,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 1,
        lease_id: Some("lease-f2".to_string()),
        lease_ttl_refreshed: true,
    });
    assert!(gate.current_lease_expiry_ns() > expiry_before, "matching beat must extend TTL");
    server.shutdown();
}

#[test]
fn test_m4_epoch_increments_for_intent_outcome_and_aborted() {
    let env = TestEnv::new();
    let journal = PresendJournal::open(&env.journal_path).expect("open");
    let e0 = journal.change_epoch();

    // 1. Intent append bumps epoch
    journal.append_intent(&dummy_open_order("ep-1", 1)).unwrap();
    let e1 = journal.change_epoch();
    assert_eq!(e1, e0 + 1, "append_intent must bump change_epoch by 1");
    let open1 = journal.open_orders_cached().expect("cached after intent");
    assert_eq!(open1.len(), 1);
    assert_eq!(open1[0].order_id, "ep-1");

    // 2. Second intent append bumps epoch
    journal.append_intent(&dummy_open_order("ep-2", 2)).unwrap();
    let e2 = journal.change_epoch();
    assert_eq!(e2, e1 + 1, "second append_intent must bump change_epoch");
    let open2 = journal.open_orders_cached().expect("cached after intent 2");
    assert_eq!(open2.len(), 2);

    // 3. Outcome append bumps epoch
    journal.append_outcome("ep-1", "success", 1000).unwrap();
    let e3 = journal.change_epoch();
    assert_eq!(e3, e2 + 1, "append_outcome must bump change_epoch by 1");
    let open3 = journal.open_orders_cached().expect("cached after outcome");
    assert_eq!(open3.len(), 1, "ep-1 completed; only ep-2 remains open");
    assert_eq!(open3[0].order_id, "ep-2");

    // 4. Abort append bumps epoch
    journal.append_aborted("ep-2", "timeout").unwrap();
    let e4 = journal.change_epoch();
    assert_eq!(e4, e3 + 1, "append_aborted must bump change_epoch by 1");
    let open4 = journal.open_orders_cached().expect("cached after abort");
    assert_eq!(open4.len(), 0, "all orders completed");
}

#[test]
fn test_hello_scan_outside_inner_lock_does_not_block_append() {
    let env = TestEnv::new();
    let journal = Arc::new(PresendJournal::open(&env.journal_path).expect("open"));

    // Write 50 orders so the journal has data
    for i in 0..50 {
        journal.append_intent(&dummy_open_order(&format!("bg-{}", i), i + 1)).unwrap();
    }

    // Trigger open_orders_cached concurrently with an append_intent
    let j_clone = journal.clone();
    let barrier = Arc::new(std::sync::Barrier::new(2));
    let b_clone = barrier.clone();

    let scan_handle = std::thread::spawn(move || {
        b_clone.wait();
        j_clone.open_orders_cached().expect("open orders scan")
    });

    barrier.wait();
    let t0 = std::time::Instant::now();
    let res = journal.append_intent(&dummy_open_order("hot-ord", 999));
    let elapsed = t0.elapsed();

    assert!(res.is_ok());
    // Append must finish within 50 ms even with concurrent scan running
    assert!(
        elapsed < std::time::Duration::from_millis(50),
        "ANTI-FABRICATION: Hot-path append must execute without waiting for journal scan: elapsed {:?}",
        elapsed
    );

    let orders = scan_handle.join().unwrap();
    assert!(orders.len() >= 50);
}
