//! Integration tests covering all 12 stop paths for P4D Kill Chain drill.
//!
//! Stop paths tested:
//! 1. LIVE_STOP appears while idle
//! 2. LIVE_STOP appears between check_and_reserve and commit_sent
//! 3. LIVE_STOP appears between commit_sent and send_raw
//! 4. LIVE_STOP appears after send before outcome
//! 5. bridge disconnect / heartbeat > 3 s
//! 6. governor_ok = false
//! 7. revoke_lease
//! 8. SENDER_HALTED
//! 9. JOURNAL_FULL
//! 10. FUNDS_RING_FULL
//! 11. SIGTERM
//! 12. SIGKILL

mod common;

use common::get_golden_path;
use rh_ctl::clock::SystemClock;
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{CheckOrder, Gate, GateConfig};
use rh_ctl::journal::{JournalOptions, PresendJournal, INTENT_V2_SLOT_SIZE};
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::tracker::OutcomeTracker;
use serde_json::{json, Value};
use std::fs::File;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::Arc;
use std::time::{Duration, Instant};

fn get_harness_bin() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_rh-ctl-harness"))
}

fn pick_unused_loopback_port() -> u16 {
    let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("bind free port");
    listener.local_addr().unwrap().port()
}

fn read_line(reader: &mut BufReader<UnixStream>, timeout: Duration) -> String {
    reader.get_ref().set_read_timeout(Some(timeout)).expect("set timeout");
    let mut line = String::new();
    reader.read_line(&mut line).expect("read line from UDS");
    assert!(!line.trim().is_empty(), "unexpected empty line from UDS");
    line.trim().to_string()
}

fn read_msg_of_type(reader: &mut BufReader<UnixStream>, expected_type: &str, timeout: Duration) -> Value {
    let deadline = Instant::now() + timeout;
    loop {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            panic!("timed out waiting for message of type '{}'", expected_type);
        }
        let line = read_line(reader, remaining);
        if let Ok(val) = serde_json::from_str::<Value>(&line)
            && val.get("type").and_then(|t| t.as_str()) == Some(expected_type)
        {
            return val;
        }
    }
}

fn send_json(stream: &mut UnixStream, val: &Value) {
    let mut msg = serde_json::to_string(val).expect("serialize json");
    msg.push('\n');
    stream.write_all(msg.as_bytes()).expect("write to UDS");
    stream.flush().expect("flush UDS");
}

struct TestEnv {
    tmp_root: tempfile::TempDir,
    sock_path: PathBuf,
    state_dir: PathBuf,
    kill_file: PathBuf,
    mock_rpc_addr: String,
}

impl TestEnv {
    fn new() -> Self {
        let tmp_root = tempfile::tempdir().expect("tempdir");
        let sock_dir = tmp_root.path().join("run");
        std::fs::create_dir_all(&sock_dir).expect("create sock dir");
        std::fs::set_permissions(&sock_dir, std::fs::Permissions::from_mode(0o700))
            .expect("chmod 0700");
        let sock_path = sock_dir.join("ctl.sock");

        let state_dir = tmp_root.path().join("state");
        std::fs::create_dir_all(&state_dir).expect("create state dir");
        std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700))
            .expect("chmod 0700");

        let kill_file = state_dir.join("LIVE_STOP");
        let rpc_port = pick_unused_loopback_port();
        let mock_rpc_addr = format!("127.0.0.1:{}", rpc_port);

        Self {
            tmp_root,
            sock_path,
            state_dir,
            kill_file,
            mock_rpc_addr,
        }
    }

    fn prepare_synthetic_order(&self) -> PathBuf {
        let golden_path = get_golden_path();
        let golden_file = File::open(&golden_path).expect("open golden file");
        let reader = BufReader::new(golden_file);
        let mut golden_line = None;
        for l in reader.lines() {
            let line = l.expect("line");
            if let Ok(rec) = serde_json::from_str::<Value>(&line)
                && rec.get("expected").and_then(|v| v.as_str()) == Some("ok")
            {
                golden_line = Some(line);
                break;
            }
        }
        let golden_line = golden_line.expect("found golden ok case");
        let synth_path = self.tmp_root.path().join("synthetic_orders.jsonl");
        std::fs::write(&synth_path, format!("{}\n", golden_line)).expect("write synthetic order");
        synth_path
    }

    fn wait_for_socket(&self, timeout: Duration) {
        let start = Instant::now();
        while !self.sock_path.exists() {
            if start.elapsed() > timeout {
                panic!("socket not created in time: {:?}", self.sock_path);
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    }
}

// ----------------------------------------------------------------------------
// Row 1: LIVE_STOP appears while idle
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_1_live_stop_idle() {
    let env = TestEnv::new();
    let bin = get_harness_bin();

    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr)
        .spawn()
        .expect("spawn harness");

    env.wait_for_socket(Duration::from_secs(5));

    let mut stream = UnixStream::connect(&env.sock_path).expect("connect UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));

    // Handshake
    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1000,
            "lease_id": "idle-lease",
            "max_orders": 5,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    let _ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));

    send_json(
        &mut stream,
        &json!({
            "type": "heartbeat",
            "seq": 2,
            "ts_ms": 1000,
            "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": "idle-lease",
            "lease_ttl_refreshed": true
        }),
    );

    // Touch LIVE_STOP while harness is idle
    std::fs::write(&env.kill_file, b"STOP").expect("touch LIVE_STOP");

    // Client must receive halted message with reason "LIVE_STOP_PRESENT"
    let halted = read_msg_of_type(&mut reader, "halted", Duration::from_secs(5));
    assert_eq!(halted["type"], "halted");
    assert_eq!(halted["reason"], "LIVE_STOP_PRESENT");

    // Harness process must exit non-zero
    let exit_status = child.wait().expect("child exit");
    assert!(!exit_status.success(), "expected non-zero exit on LIVE_STOP");
}

// ----------------------------------------------------------------------------
// Row 2: LIVE_STOP appears between check_and_reserve and commit_sent
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_2_live_stop_between_reserve_and_commit() {
    let env = TestEnv::new();
    let synth_orders = env.prepare_synthetic_order();
    let bin = get_harness_bin();

    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synth_orders)
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr)
        .arg("--exit-after-orders")
        .env("RH_TEST_HOOK_BEFORE_COMMIT", "1")
        .env("RH_TEST_PAUSE_BEFORE_COMMIT_MS", "800")
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn harness");

    env.wait_for_socket(Duration::from_secs(5));

    let mut stream = UnixStream::connect(&env.sock_path).expect("connect UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));

    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1000,
            "lease_id": "test-lease-r2",
            "max_orders": 5,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    let _ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));

    send_json(
        &mut stream,
        &json!({
            "type": "heartbeat",
            "seq": 2,
            "ts_ms": 1000,
            "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": "test-lease-r2",
            "lease_ttl_refreshed": true
        }),
    );

    // Read stderr from child until "RH_TEST: BEFORE_COMMIT" appears
    let mut stderr = BufReader::new(child.stderr.take().unwrap());
    let mut line = String::new();
    let start = Instant::now();
    loop {
        line.clear();
        if stderr.read_line(&mut line).unwrap() == 0 || start.elapsed() > Duration::from_secs(5) {
            break;
        }
        if line.contains("RH_TEST: BEFORE_COMMIT") {
            break;
        }
    }

    // Touch LIVE_STOP before commit proceeds
    std::fs::write(&env.kill_file, b"STOP").expect("touch LIVE_STOP");

    // Client must receive halted message
    let halted = read_msg_of_type(&mut reader, "halted", Duration::from_secs(5));
    assert_eq!(halted["type"], "halted");
    assert_eq!(halted["reason"], "LIVE_STOP_PRESENT");

    let exit_status = child.wait().expect("child exit");
    assert!(!exit_status.success(), "expected non-zero exit");

    // Presend journal recovery should show 0 open orders (permit was aborted before commit)
    let journal_path = env.state_dir.join("presend_intent.bin");
    let journal = PresendJournal::open(&journal_path).expect("open journal");
    let open = journal.recover_open_orders().expect("recover");
    assert_eq!(open.len(), 0, "aborted order must not be open");
}

// ----------------------------------------------------------------------------
// Row 3: LIVE_STOP appears between commit_sent and send_raw
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_3_live_stop_between_commit_and_send() {
    let env = TestEnv::new();
    let synth_orders = env.prepare_synthetic_order();
    let bin = get_harness_bin();

    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synth_orders)
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr)
        .arg("--exit-after-orders")
        .env("RH_TEST_HOOK_AFTER_COMMIT_BEFORE_SEND", "1")
        .env("RH_TEST_PAUSE_AFTER_COMMIT_MS", "800")
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn harness");

    env.wait_for_socket(Duration::from_secs(5));

    let mut stream = UnixStream::connect(&env.sock_path).expect("connect UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));

    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1000,
            "lease_id": "test-lease-r3",
            "max_orders": 5,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    let _ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));

    send_json(
        &mut stream,
        &json!({
            "type": "heartbeat",
            "seq": 2,
            "ts_ms": 1000,
            "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": "test-lease-r3",
            "lease_ttl_refreshed": true
        }),
    );

    // Read stderr until "RH_TEST: AFTER_COMMIT_BEFORE_SEND"
    let mut stderr = BufReader::new(child.stderr.take().unwrap());
    let mut line = String::new();
    let start = Instant::now();
    loop {
        line.clear();
        if stderr.read_line(&mut line).unwrap() == 0 || start.elapsed() > Duration::from_secs(5) {
            break;
        }
        if line.contains("RH_TEST: AFTER_COMMIT_BEFORE_SEND") {
            break;
        }
    }

    // Touch LIVE_STOP after commit before send
    std::fs::write(&env.kill_file, b"STOP").expect("touch LIVE_STOP");

    // Client receives order_sent (from commit), order_outcome (not_included), and halted
    let outcome = read_msg_of_type(&mut reader, "order_outcome", Duration::from_secs(5));
    assert_eq!(outcome["type"], "order_outcome");
    assert_eq!(outcome["result"], "not_included");

    let halted = read_msg_of_type(&mut reader, "halted", Duration::from_secs(5));
    assert_eq!(halted["type"], "halted");
    assert_eq!(halted["reason"], "LIVE_STOP_PRESENT");

    let exit_status = child.wait().expect("child exit");
    assert!(!exit_status.success(), "expected non-zero exit");

    // Presend journal recovery should show 0 open orders (outcome was recorded as not_included)
    let journal_path = env.state_dir.join("presend_intent.bin");
    let journal = PresendJournal::open(&journal_path).expect("open journal");
    let open = journal.recover_open_orders().expect("recover");
    assert_eq!(open.len(), 0, "committed order had durable outcome recorded");
}

// ----------------------------------------------------------------------------
// Row 4: LIVE_STOP appears after send before outcome
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_4_live_stop_after_send_before_outcome() {
    let env = TestEnv::new();
    let synth_orders = env.prepare_synthetic_order();
    let bin = get_harness_bin();

    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synth_orders)
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr)
        .arg("--synthetic-outcome-delay-ms")
        .arg("600")
        .arg("--exit-after-orders")
        .spawn()
        .expect("spawn harness");

    env.wait_for_socket(Duration::from_secs(5));

    let mut stream = UnixStream::connect(&env.sock_path).expect("connect UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));

    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1000,
            "lease_id": "test-lease-r4",
            "max_orders": 5,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    let _ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));

    send_json(
        &mut stream,
        &json!({
            "type": "heartbeat",
            "seq": 2,
            "ts_ms": 1000,
            "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": "test-lease-r4",
            "lease_ttl_refreshed": true
        }),
    );

    // Order is broadcast over network: receive order_sent
    let sent = read_msg_of_type(&mut reader, "order_sent", Duration::from_secs(5));
    assert_eq!(sent["type"], "order_sent");

    // Order is in flight! Touch LIVE_STOP before receipt/outcome finishes
    std::fs::write(&env.kill_file, b"STOP").expect("touch LIVE_STOP");

    // Client receives halted
    let halted = read_msg_of_type(&mut reader, "halted", Duration::from_secs(5));
    assert_eq!(halted["type"], "halted");
    assert_eq!(halted["reason"], "LIVE_STOP_PRESENT");

    // BUT in-flight order MUST still be tracked to outcome!
    let outcome = read_msg_of_type(&mut reader, "order_outcome", Duration::from_secs(5));
    assert_eq!(outcome["type"], "order_outcome");
    assert_eq!(outcome["result"], "success");

    // Send outcome_ack for the tracked order
    send_json(
        &mut stream,
        &json!({
            "type": "outcome_ack",
            "seq": 3,
            "ts_ms": 1000,
            "order_id": outcome["order_id"],
            "governor_ok": true,
            "lease_remaining_orders": 4,
            "lease_remaining_wei": 999_000_000_000_000_000u128
        }),
    );

    // Harness exits non-zero due to halt
    let exit_status = child.wait().expect("child exit");
    assert!(!exit_status.success(), "expected non-zero exit");
}

// ----------------------------------------------------------------------------
// Row 5: bridge disconnect / heartbeat > 3 s
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_5_heartbeat_timeout() {
    let env = TestEnv::new();
    let bin = get_harness_bin();

    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr)
        .arg("--halt-on-heartbeat-timeout")
        .spawn()
        .expect("spawn harness");

    env.wait_for_socket(Duration::from_secs(5));

    let mut stream = UnixStream::connect(&env.sock_path).expect("connect UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));

    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1000,
            "lease_id": "test-lease-r5",
            "max_orders": 5,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    let _ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));

    // Send single heartbeat
    send_json(
        &mut stream,
        &json!({
            "type": "heartbeat",
            "seq": 2,
            "ts_ms": 1000,
            "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": "test-lease-r5",
            "lease_ttl_refreshed": true
        }),
    );

    // Stop sending heartbeats: sleep > 3.0s (e.g. 3.5s)
    let halted = read_msg_of_type(&mut reader, "halted", Duration::from_secs(6));
    assert_eq!(halted["type"], "halted");
    assert_eq!(halted["reason"], "HEARTBEAT_TIMEOUT");

    let exit_status = child.wait().expect("child exit");
    assert!(!exit_status.success(), "expected non-zero exit on heartbeat timeout");
}

// ----------------------------------------------------------------------------
// Row 6: governor_ok = false
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_6_governor_ok_false() {
    let env = TestEnv::new();
    let bin = get_harness_bin();

    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr)
        .spawn()
        .expect("spawn harness");

    env.wait_for_socket(Duration::from_secs(5));

    let mut stream = UnixStream::connect(&env.sock_path).expect("connect UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));

    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1000,
            "lease_id": "test-lease-r6",
            "max_orders": 5,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    let _ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));

    // Send heartbeat with governor_ok = false
    send_json(
        &mut stream,
        &json!({
            "type": "heartbeat",
            "seq": 2,
            "ts_ms": 1000,
            "governor_ok": false,
            "daily_remaining_wei": 0,
            "lease_id": "test-lease-r6",
            "lease_ttl_refreshed": false
        }),
    );

    // Wait for idle lease_ack: lease should be revoked (lease_id is null)
    let idle_ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));
    assert!(idle_ack["lease_id"].is_null(), "governor_ok=false must deactivate lease");

    // Clean exit
    drop(stream);
    let _ = child.kill();
    let _ = child.wait();
}

// ----------------------------------------------------------------------------
// Row 7: revoke_lease
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_7_revoke_lease() {
    let env = TestEnv::new();
    let bin = get_harness_bin();

    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr)
        .spawn()
        .expect("spawn harness");

    env.wait_for_socket(Duration::from_secs(5));

    let mut stream = UnixStream::connect(&env.sock_path).expect("connect UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));

    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1000,
            "lease_id": "test-lease-r7",
            "max_orders": 5,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    let _ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));

    // Send revoke_lease message
    send_json(
        &mut stream,
        &json!({
            "type": "revoke_lease",
            "seq": 2,
            "ts_ms": 1001,
            "lease_id": "test-lease-r7",
            "reason": "risk_limit_hit"
        }),
    );

    // Harness re-sends hello message per M6+ specification
    let re_hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    assert_eq!(re_hello["type"], "hello");

    drop(stream);
    let _ = child.kill();
    let _ = child.wait();
}

// ----------------------------------------------------------------------------
// Row 8: SENDER_HALTED
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_8_sender_halted() {
    let env = TestEnv::new();
    let synth_orders = env.prepare_synthetic_order();
    let bin = get_harness_bin();

    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synth_orders)
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr)
        .arg("--mock-seq-wrong-hash")
        .arg("--exit-after-orders")
        .spawn()
        .expect("spawn harness");

    env.wait_for_socket(Duration::from_secs(5));

    let mut stream = UnixStream::connect(&env.sock_path).expect("connect UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));

    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1000,
            "lease_id": "test-lease-r8",
            "max_orders": 5,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    let _ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));

    send_json(
        &mut stream,
        &json!({
            "type": "heartbeat",
            "seq": 2,
            "ts_ms": 1000,
            "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": "test-lease-r8",
            "lease_ttl_refreshed": true
        }),
    );

    // Mock sequencer returns wrong hash -> sender halts -> halts gate
    let halted = read_msg_of_type(&mut reader, "halted", Duration::from_secs(5));
    assert_eq!(halted["type"], "halted");
    assert!(halted["reason"].as_str().unwrap().starts_with("SENDER_HALTED:"));

    let exit_status = child.wait().expect("child exit");
    assert!(!exit_status.success(), "expected non-zero exit on sender halt");
}

// ----------------------------------------------------------------------------
// Row 9: JOURNAL_FULL
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_9_journal_full() {
    let tmp = tempfile::tempdir().expect("tempdir");
    std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700))
        .expect("chmod 0700 tmp");
    let state_file = tmp.path().join("state.json");
    let kill_file = tmp.path().join("LIVE_STOP");
    let journal_path = tmp.path().join("journal.bin");
    let events_path = tmp.path().join("events.jsonl");

    // Capacity of exactly 1 intent slot
    let options = JournalOptions {
        capacity: (INTENT_V2_SLOT_SIZE + 200) as u64,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 0,
    };
    let journal = Arc::new(PresendJournal::open_with_options(&journal_path, options).unwrap());
    let clock = Arc::new(SystemClock::new());
    let state_flock = StateFlock::acquire(&state_file);
    let kill_checker = KillFileChecker::new(kill_file);
    let events = Arc::new(EventsLogger::open(&events_path).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());

    let gate_cfg = GateConfig {
        mode: "mock-live".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 10,
        initial_nonce: 0,
        executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
    };

    let gate = Gate::new(
        clock,
        gate_cfg,
        state_flock,
        kill_checker,
        journal.clone(),
        events,
        tracker,
    );

    gate.grant_lease(&rh_ctl::types::GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "L1".to_string(),
        max_orders: 10,
        max_spend_wei: 1_000_000_000,
        max_gas_wei_per_order: 100_000,
        ttl_s: 3600,
        nonce_expected: 0,
    })
    .unwrap();

    gate.process_heartbeat(&rh_ctl::types::Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000,
        lease_id: "L1".to_string(),
        lease_ttl_refreshed: false,
    });

    let order1 = CheckOrder {
        order_id: "ord-1".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: 0.0,
        nonce: 0,
        worst_case_wei: 10_000,
    };
    let mut permit1 = gate.check_and_reserve(&order1).expect("reserve 1");
    gate.commit_sent(&mut permit1, "0xaaa".to_string(), 100).expect("commit 1");

    gate.report_outcome("ord-1", rh_ctl::types::OutcomeResult::Success, 1000, Some(100), Some(1), vec![]).unwrap();
    gate.process_outcome_ack(&rh_ctl::types::OutcomeAck {
        seq: 3,
        ts_ms: 1001,
        order_id: "ord-1".to_string(),
        governor_ok: true,
        lease_remaining_orders: 9,
        lease_remaining_wei: 900_000,
    });

    assert!(journal.is_full());

    let order2 = CheckOrder {
        order_id: "ord-2".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: 0.0,
        nonce: 1,
        worst_case_wei: 10_000,
    };

    // When journal is full, Gate refuses with JournalFull AND halts with JOURNAL_FULL
    let refusal = gate.check_and_reserve(&order2).expect_err("must refuse");
    assert_eq!(refusal.reason, rh_ctl::error::RefusalReason::JournalFull);
    assert!(gate.is_halted(), "gate must halt when journal is full");
    assert_eq!(gate.halt_reason(), Some("JOURNAL_FULL".to_string()));
}

// ----------------------------------------------------------------------------
// Row 10: FUNDS_RING_FULL
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_10_funds_ring_full() {
    let tmp = tempfile::tempdir().expect("tempdir");
    std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700))
        .expect("chmod 0700 tmp");
    let state_file = tmp.path().join("state.json");
    let kill_file = tmp.path().join("LIVE_STOP");
    let journal_path = tmp.path().join("journal.bin");
    let events_path = tmp.path().join("events.jsonl");

    let journal = Arc::new(PresendJournal::open(&journal_path).unwrap());
    let clock = Arc::new(SystemClock::new());
    let state_flock = StateFlock::acquire(&state_file);
    let kill_checker = KillFileChecker::new(kill_file);

    // Tiny capacity of 2 items
    let events = Arc::new(EventsLogger::open_with_capacities(&events_path, 2, 2).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());


    let gate_cfg = GateConfig {
        mode: "mock-live".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 10,
        initial_nonce: 0,
        executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
    };

    let gate = Gate::new(
        clock,
        gate_cfg,
        state_flock,
        kill_checker,
        journal,
        events.clone(),
        tracker,
    );

    gate.grant_lease(&rh_ctl::types::GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "L1".to_string(),
        max_orders: 10,
        max_spend_wei: 1_000_000_000,
        max_gas_wei_per_order: 100_000,
        ttl_s: 3600,
        nonce_expected: 0,
    })
    .unwrap();

    // Fill up the tiny 2-item ring directly
    let ev1 = rh_ctl::events::FundsEvent::new_halted(1000, 1, "test");
    let ev2 = rh_ctl::events::FundsEvent::new_halted(1001, 2, "test");
    events.emit_funds(ev1).unwrap();
    events.emit_funds(ev2).unwrap();

    // Next emit_funds through Gate will fail-closed and halt Gate with FUNDS_RING_FULL
    let order = CheckOrder {
        order_id: "ord-1".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: 0.0,
        nonce: 0,
        worst_case_wei: 10_000,
    };
    let mut permit = gate.check_and_reserve(&order).expect("reserve");
    let _ = gate.commit_sent(&mut permit, "0xhash".to_string(), 100);

    assert!(gate.is_halted(), "gate must halt when funds ring is full");
    assert_eq!(gate.halt_reason(), Some("FUNDS_RING_FULL".to_string()));
}

// ----------------------------------------------------------------------------
// Row 11: SIGTERM
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_11_sigterm() {
    let env = TestEnv::new();
    let bin = get_harness_bin();

    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr)
        .spawn()
        .expect("spawn harness");

    env.wait_for_socket(Duration::from_secs(5));

    let mut stream = UnixStream::connect(&env.sock_path).expect("connect UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));

    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1000,
            "lease_id": "test-lease-r11",
            "max_orders": 5,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    let _ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));

    // Send SIGTERM to the process
    let pid = child.id() as i32;
    unsafe {
        libc::kill(pid, libc::SIGTERM);
    }

    // Client must receive halted with reason "SIGTERM"
    let halted = read_msg_of_type(&mut reader, "halted", Duration::from_secs(5));
    assert_eq!(halted["type"], "halted");
    assert_eq!(halted["reason"], "SIGTERM");

    let exit_status = child.wait().expect("child exit");
    assert!(!exit_status.success(), "expected non-zero exit on SIGTERM");
}

// ----------------------------------------------------------------------------
// Row 12: SIGKILL
// ----------------------------------------------------------------------------
#[test]
fn test_stop_path_12_sigkill() {
    let env = TestEnv::new();
    let synth_orders = env.prepare_synthetic_order();
    let bin = get_harness_bin();

    // 1. Spawn harness with pause after intent before send
    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synth_orders)
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr)
        .env("RH_TEST_PAUSE_AFTER_INTENT_BEFORE_SEND", "1")
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn harness");

    env.wait_for_socket(Duration::from_secs(5));

    let mut stream = UnixStream::connect(&env.sock_path).expect("connect UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));

    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1000,
            "lease_id": "test-lease-r12",
            "max_orders": 5,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    let _ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));

    send_json(
        &mut stream,
        &json!({
            "type": "heartbeat",
            "seq": 2,
            "ts_ms": 1000,
            "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": "test-lease-r12",
            "lease_ttl_refreshed": true
        }),
    );

    // Wait for "RH_TEST: INTENT_DURABLE_BEFORE_SEND"
    let mut stderr = BufReader::new(child.stderr.take().unwrap());
    let mut line = String::new();
    let start = Instant::now();
    loop {
        line.clear();
        if stderr.read_line(&mut line).unwrap() == 0 || start.elapsed() > Duration::from_secs(5) {
            break;
        }
        if line.contains("RH_TEST: INTENT_DURABLE_BEFORE_SEND") {
            break;
        }
    }

    // Abruptly kill with SIGKILL (kill -9)
    let pid = child.id() as i32;
    unsafe {
        libc::kill(pid, libc::SIGKILL);
    }
    let exit_status = child.wait().expect("child exit");
    assert!(!exit_status.success(), "killed by SIGKILL");

    drop(stream);
    let _ = std::fs::remove_file(&env.sock_path);

    // 2. Restart harness on the SAME state-dir to verify crash recovery
    let mut child2 = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr)
        .spawn()
        .expect("restart harness");

    env.wait_for_socket(Duration::from_secs(5));

    let stream2 = UnixStream::connect(&env.sock_path).expect("connect UDS 2");
    let mut reader2 = BufReader::new(stream2);

    let hello2 = read_msg_of_type(&mut reader2, "hello", Duration::from_secs(5));
    assert_eq!(hello2["type"], "hello");

    let open_orders = hello2["open_orders"].as_array().expect("open_orders array");
    assert_eq!(open_orders.len(), 1, "unsettled intent must be recovered in open_orders");
    assert_eq!(open_orders[0]["order_id"], "syn_0");

    let _ = child2.kill();
    let _ = child2.wait();
}
