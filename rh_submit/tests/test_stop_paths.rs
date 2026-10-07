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
//!
//! Extra rows: 5b bridge disconnect, 6b/7b no new order after governor_ok=false / revoke_lease
//! (with a positive control 6c), 9b JOURNAL_FULL through the real harness, 11b SIGTERM with an
//! order in flight.

mod common;

use common::{get_golden_path, golden_inputs};
use rh_ctl::clock::{Clock, SystemClock};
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


/// Per-test hard deadline (seconds). A regression that makes a stop path hang FAILS the run
/// (watchdog kills the harness child and aborts the test process) instead of hanging forever.
const STOP_TEST_DEADLINE_S: u64 = 45;

/// Kills the harness child on drop (also on panic, so no orphan harness is left behind) and
/// arms a watchdog thread that aborts the test process if the test is still running after
/// `deadline_s` seconds.
struct ChildGuard {
    pid: u32,
    done: Arc<std::sync::atomic::AtomicBool>,
}

impl ChildGuard {
    fn arm(pid: u32, deadline_s: u64) -> Self {
        let done = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let d = done.clone();
        std::thread::spawn(move || {
            let start = Instant::now();
            while start.elapsed() < Duration::from_secs(deadline_s) {
                if d.load(std::sync::atomic::Ordering::SeqCst) {
                    return;
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            eprintln!(
                "STOP-PATH TEST DEADLINE EXCEEDED ({} s): harness pid {} still alive/test not finished; killing harness and aborting (HANG == FAIL)",
                deadline_s, pid
            );
            unsafe { libc::kill(pid as i32, libc::SIGKILL) };
            std::process::exit(101);
        });
        Self { pid, done }
    }
}

impl Drop for ChildGuard {
    fn drop(&mut self) {
        self.done.store(true, std::sync::atomic::Ordering::SeqCst);
        unsafe { libc::kill(self.pid as i32, libc::SIGKILL) };
    }
}


fn now_ms() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_millis() as u64
}

/// Waits (bounded) until the harness prints `marker` on stderr. Panics on timeout/EOF so a missing
/// hook FAILS instead of blocking. Keeps draining stderr in a background thread afterwards.
fn wait_stderr_marker(child: &mut std::process::Child, marker: &str, timeout: Duration) {
    let stderr = child.stderr.take().expect("stderr piped");
    let (tx, rx) = std::sync::mpsc::channel::<String>();
    std::thread::spawn(move || {
        for l in BufReader::new(stderr).lines().map_while(Result::ok) {
            eprintln!("[harness-stderr {}] {}", std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis(), l.chars().take(90).collect::<String>());
            let _ = tx.send(l);
        }
    });
    let deadline = Instant::now() + timeout;
    loop {
        let remaining = deadline.saturating_duration_since(Instant::now());
        match rx.recv_timeout(remaining) {
            Ok(l) if l.contains(marker) => return,
            Ok(_) => {}
            Err(e) => panic!("stderr marker '{}' not seen: {:?}", marker, e),
        }
    }
}

/// Reads messages until every type in `wanted` has been seen at least once (any arrival order),
/// returning the first message of each type. Panics (does not hang) on timeout/EOF.
fn collect_msgs(
    reader: &mut BufReader<UnixStream>,
    wanted: &[&str],
    timeout: Duration,
) -> std::collections::HashMap<String, Value> {
    let deadline = Instant::now() + timeout;
    let mut got: std::collections::HashMap<String, Value> = std::collections::HashMap::new();
    while wanted.iter().any(|w| !got.contains_key(*w)) {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            panic!("timed out; wanted {:?}, got {:?}", wanted, got.keys().collect::<Vec<_>>());
        }
        let line = read_line(reader, remaining);
        if let Ok(val) = serde_json::from_str::<Value>(&line)
            && let Some(t) = val.get("type").and_then(|t| t.as_str())
            && wanted.contains(&t)
        {
            got.entry(t.to_string()).or_insert(val);
        }
    }
    got
}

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
    let n = reader.read_line(&mut line).expect("read line from UDS");
    assert!(n > 0, "UDS EOF at {} ms: harness closed the connection before the expected message arrived", std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis());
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
        eprintln!("[client {:?}] (waiting for '{}') skipped: {}", std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis(), expected_type, line.chars().take(90).collect::<String>());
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
        // Re-stamp the golden order so it is fresh and consistent with the harness' mock head
        // (same recipe as test_kill9_recovery::prepare_test_order).
        let mut rec: Value = serde_json::from_str(&golden_line).expect("parse golden line");
        let now_sec = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs_f64();
        rec["inputs"]["now_unix"] = json!(now_sec);
        rec["inputs"]["l2_head_block"] = json!(80507010u64);
        rec["inputs"]["order"]["quote_block"] = json!(80507010u64);
        rec["inputs"]["nonce"] = json!(0u64);
        rec["inputs"] = golden_inputs(&rec["inputs"]);
        let golden_line = serde_json::to_string(&rec).unwrap();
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
    let _guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);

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
            "ts_ms": now_ms(),
            "lease_id": "idle-lease",
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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
            "ts_ms": now_ms(),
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
    let _guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);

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
            "ts_ms": now_ms(),
            "lease_id": "test-lease-r2",
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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
            "ts_ms": now_ms(),
            "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": "test-lease-r2",
            "lease_ttl_refreshed": true
        }),
    );

    // Read stderr from child until "RH_TEST: BEFORE_COMMIT" appears
    wait_stderr_marker(&mut child, "RH_TEST: BEFORE_COMMIT", Duration::from_secs(10));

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
    let _guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);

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
            "ts_ms": now_ms(),
            "lease_id": "test-lease-r3",
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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
            "ts_ms": now_ms(),
            "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": "test-lease-r3",
            "lease_ttl_refreshed": true
        }),
    );

    // Read stderr until "RH_TEST: AFTER_COMMIT_BEFORE_SEND"
    wait_stderr_marker(&mut child, "RH_TEST: AFTER_COMMIT_BEFORE_SEND", Duration::from_secs(10));

    // Touch LIVE_STOP after commit before send
    std::fs::write(&env.kill_file, b"STOP").expect("touch LIVE_STOP");

    // Client receives order_sent (from commit), halted (watcher, immediately) and later
    // order_outcome (not_included, from the post-commit stop path): arrival order is not fixed.
    let msgs = collect_msgs(&mut reader, &["order_outcome", "halted"], Duration::from_secs(10));
    assert_eq!(msgs["order_outcome"]["result"], "not_included");
    assert_eq!(msgs["order_outcome"]["order_id"], "syn_0");
    assert_eq!(msgs["halted"]["reason"], "LIVE_STOP_PRESENT");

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
    let _guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);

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
            "ts_ms": now_ms(),
            "lease_id": "test-lease-r4",
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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
            "ts_ms": now_ms(),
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
            "ts_ms": now_ms(),
            "order_id": outcome["order_id"],
            "governor_ok": true,
            "lease_remaining_orders": 4,
            "lease_remaining_wei": 9_900_000_000_000_000u128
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
    let _guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);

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
            "ts_ms": now_ms(),
            "lease_id": "test-lease-r5",
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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
            "ts_ms": now_ms(),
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
    let _guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);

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
            "ts_ms": now_ms(),
            "lease_id": "test-lease-r6",
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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
            "ts_ms": now_ms(),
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
    let _guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);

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
            "ts_ms": now_ms(),
            "lease_id": "test-lease-r7",
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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
            "ts_ms": now_ms() + 1,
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
    let _guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);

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
            "ts_ms": now_ms(),
            "lease_id": "test-lease-r8",
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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
            "ts_ms": now_ms(),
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

    // Capacity of exactly 1 intent slot + 1 outcome slot (m10: outcome padded to 512B)
    let options = JournalOptions {
        capacity: (INTENT_V2_SLOT_SIZE * 2) as u64,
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
        max_head_age_ms: 300,
        initial_nonce: 0,
        executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        require_nonce_snapshot: true,
        nonce_ahead_grace_ns: 500_000_000,
        poller_stale_bound_ns: 2_000_000_000,
        poller_continuous_stale_halt_ns: 10_000_000_000,
    };

    let gate = Gate::new(
        clock.clone(),
        gate_cfg,
        state_flock,
        kill_checker,
        journal.clone(),
        events,
        tracker,
    );
    let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        0,
        0,
        clock.monotonic_now_ns().max(1),
    ));
    gate.set_nonce_snapshot(snapshot.clone());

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
        lease_id: Some("L1".to_string()),
        lease_ttl_refreshed: false,
    });

    let order1 = CheckOrder {
        order_id: "ord-1".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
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
    snapshot.update(1, 0, clock.monotonic_now_ns());

    assert!(journal.is_full());

    let order2 = CheckOrder {
        order_id: "ord-2".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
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
        max_head_age_ms: 300,
        initial_nonce: 0,
        executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        require_nonce_snapshot: true,
        nonce_ahead_grace_ns: 500_000_000,
        poller_stale_bound_ns: 2_000_000_000,
        poller_continuous_stale_halt_ns: 10_000_000_000,
    };

    let gate = Gate::new(
        clock.clone(),
        gate_cfg,
        state_flock,
        kill_checker,
        journal,
        events.clone(),
        tracker,
    );
    let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        0,
        0,
        clock.monotonic_now_ns(),
    ));
    gate.set_nonce_snapshot(snapshot);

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
        lease_id: Some("L1".to_string()),
        lease_ttl_refreshed: true,
    });

    // The events writer thread drains the ring every ~2 ms, so fill it and trigger an emitting Gate
    // operation back-to-back (a refusal emits a funds event without any fdatasync in between).
    // Retry a bounded number of times in case the writer drained the ring in the window.
    let order = CheckOrder {
        order_id: "ord-1".to_string(),
        quote_block: 1,
        head_block: 100,
        now_unix: (clock.wall_now_ms() as f64) / 1000.0,
        nonce: 0,
        worst_case_wei: 10_000,
    };
    let mut attempts = 0u32;
    while !gate.is_halted() && attempts < 200 {
        attempts += 1;
        let mut filled = 0u32;
        for i in 0..64u64 {
            if events
                .emit_funds(rh_ctl::events::FundsEvent::new_halted(1000 + i, i, "test"))
                .is_err()
            {
                break;
            }
            filled += 1;
        }
        assert!(filled >= 2, "ring did not accept its 2 slots");
        let r = gate.check_and_reserve(&order);
        assert!(r.is_err(), "stale-quote order must be refused");
        std::thread::sleep(Duration::from_millis(3));
    }

    assert!(gate.is_halted(), "gate must halt when funds ring is full (after {} attempts)", attempts);
    assert_eq!(gate.halt_reason(), Some("FUNDS_RING_FULL".to_string()));

    // After the halt, no new order may be reserved.
    let order2 = CheckOrder { order_id: "ord-2".to_string(), quote_block: 100, ..order };
    assert!(gate.check_and_reserve(&order2).is_err(), "no new order after FUNDS_RING_FULL");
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
    let _guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);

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
            "ts_ms": now_ms(),
            "lease_id": "test-lease-r11",
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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
    assert_eq!(exit_status.code(), Some(143), "SIGTERM must exit with code 143, got {:?}", exit_status);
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
    let _guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);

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
            "ts_ms": now_ms(),
            "lease_id": "test-lease-r12",
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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
            "ts_ms": now_ms(),
            "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": "test-lease-r12",
            "lease_ttl_refreshed": true
        }),
    );

    // Wait for "RH_TEST: INTENT_DURABLE_BEFORE_SEND"
    wait_stderr_marker(&mut child, "RH_TEST: INTENT_DURABLE_BEFORE_SEND", Duration::from_secs(10));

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
    let _guard2 = ChildGuard::arm(child2.id(), STOP_TEST_DEADLINE_S);

    env.wait_for_socket(Duration::from_secs(5));

    let stream2 = UnixStream::connect(&env.sock_path).expect("connect UDS 2");
    let mut reader2 = BufReader::new(stream2);

    let hello2 = read_msg_of_type(&mut reader2, "hello", Duration::from_secs(5));
    assert_eq!(hello2["type"], "hello");

    let open_orders = hello2["open_orders"].as_array().expect("open_orders array");
    assert_eq!(open_orders.len(), 1, "unsettled intent must be recovered in open_orders");
    assert_eq!(open_orders[0]["order_id"], "syn_0");

    // 10d: after SIGKILL the restarted gate must derive local_nonce from journal + chain, not from a
    // config default: the unbroadcast intent (nonce 0) leaves the chain at 0 and the gate reports
    // exactly that nonce, and R2 (local next-nonce 1 > chain pending 0) latches the gate halted (hello.armed=false).
    assert_eq!(
        hello2["local_nonce"].as_u64(),
        Some(local_nonce),
        "restart local_nonce must equal the pre-kill nonce (chain still at {})",
        local_nonce
    );
    assert_eq!(
        hello2["armed"], false,
        "R2: unbroadcast journal intent must leave the restarted gate halted (hello.armed=false)"
    );

    let _ = child2.kill();
    let _ = child2.wait();
}

// ============================================================================
// Extra rows (harness-level, UDS)
// ============================================================================

struct Session {
    child: std::process::Child,
    _guard: ChildGuard,
    stream: UnixStream,
    reader: BufReader<UnixStream>,
}

/// Spawns the harness (mock-live) with `extra_args`/`envs`, connects, grants a lease and sends one
/// heartbeat (governor_ok = true).
fn start_session(
    env: &TestEnv,
    lease_id: &str,
    extra_args: &[&str],
    envs: &[(&str, &str)],
    pipe_stderr: bool,
) -> Session {
    let mut cmd = Command::new(get_harness_bin());
    cmd.arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr);
    for a in extra_args {
        cmd.arg(a);
    }
    for (k, v) in envs {
        cmd.env(k, v);
    }
    if pipe_stderr {
        cmd.stderr(Stdio::piped());
    }
    let child = cmd.spawn().expect("spawn harness");
    let guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);
    env.wait_for_socket(Duration::from_secs(5));
    let mut stream = UnixStream::connect(&env.sock_path).expect("connect UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));
    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);
    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease", "seq": 1, "ts_ms": now_ms(), "lease_id": lease_id,
            "max_orders": 3, "max_spend_wei": 10_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128, "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    loop {
        let ack = read_msg_of_type(&mut reader, "lease_ack", Duration::from_secs(5));
        if ack["lease_id"] == lease_id {
            break;
        }
    }
    send_json(
        &mut stream,
        &json!({
            "type": "heartbeat", "seq": 2, "ts_ms": now_ms(), "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128, "lease_id": lease_id,
            "lease_ttl_refreshed": true
        }),
    );
    Session { child, _guard: guard, stream, reader }
}

/// Reads whatever arrives within `window` and returns the parsed messages (never panics on
/// timeout; EOF ends the window early).
fn read_window(reader: &mut BufReader<UnixStream>, window: Duration) -> Vec<Value> {
    let deadline = Instant::now() + window;
    let mut out = Vec::new();
    loop {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            break;
        }
        reader.get_ref().set_read_timeout(Some(remaining)).expect("set timeout");
        let mut line = String::new();
        match reader.read_line(&mut line) {
            Ok(0) => break,
            Ok(_) => {
                if let Ok(v) = serde_json::from_str::<Value>(line.trim()) {
                    out.push(v);
                }
            }
            Err(_) => break,
        }
    }
    out
}

fn prepare_two_orders(env: &TestEnv) -> PathBuf {
    let one = env.prepare_synthetic_order();
    let line = std::fs::read_to_string(&one).expect("read synth");
    let two = env.tmp_root.path().join("synthetic_orders_two.jsonl");
    std::fs::write(&two, format!("{}{}", line, line)).expect("write two orders");
    two
}

fn types_of(msgs: &[Value]) -> Vec<String> {
    msgs.iter()
        .map(|m| m["type"].as_str().unwrap_or("?").to_string())
        .collect()
}

/// Lets order #1 complete (order_sent, order_outcome, outcome_ack) so that order #2 is the next
/// thing the harness will try after its pacing delay.
fn complete_first_order(sess: &mut Session) {
    let _sent = read_msg_of_type(&mut sess.reader, "order_sent", Duration::from_secs(10));
    let outcome = read_msg_of_type(&mut sess.reader, "order_outcome", Duration::from_secs(10));
    send_json(
        &mut sess.stream,
        &json!({
            "type": "outcome_ack", "seq": 3, "ts_ms": now_ms(), "order_id": outcome["order_id"],
            "governor_ok": true, "lease_remaining_orders": 2,
            "lease_remaining_wei": 9_900_000_000_000_000u128
        }),
    );
}

// Control: with no stop condition the 2nd order IS sent inside the same observation window, so the
// 6b/7b "no order_sent" assertions below are not vacuous.
#[test]
fn test_stop_path_6c_control_second_order_flows() {
    let env = TestEnv::new();
    let orders = prepare_two_orders(&env);
    let orders_s = orders.to_str().unwrap().to_string();
    let mut sess = start_session(
        &env,
        "lease-6c",
        &["--synthetic-orders", &orders_s, "--rate-per-min", "20"],
        &[],
        false,
    );
    complete_first_order(&mut sess);
    // pacing is 3 s; keep heartbeats flowing so nothing expires
    send_json(
        &mut sess.stream,
        &json!({"type": "heartbeat", "seq": 4, "ts_ms": now_ms(), "governor_ok": true,
                "daily_remaining_wei": 1_000_000_000_000_000_000u128, "lease_id": "lease-6c",
                "lease_ttl_refreshed": true}),
    );
    let second = read_msg_of_type(&mut sess.reader, "order_sent", Duration::from_secs(8));
    assert_eq!(second["order_id"], "syn_1", "control: second order must flow without a stop condition");
    let _ = sess.child.kill();
    let _ = sess.child.wait();
}

fn assert_no_second_order(sess: &mut Session, lease_id: &str, governor_ok: bool, what: &str) {
    // Window (7 s) is longer than the 3 s pacing delay, so the harness DOES attempt order #2 inside
    // it. Heartbeats keep flowing (so a heartbeat timeout cannot be what blocks the order).
    let mut msgs = Vec::new();
    let mut seq = 10u64;
    let end = Instant::now() + Duration::from_secs(7);
    while Instant::now() < end {
        send_json(
            &mut sess.stream,
            &json!({"type": "heartbeat", "seq": seq, "ts_ms": now_ms(), "governor_ok": governor_ok,
                    "daily_remaining_wei": 1_000_000_000_000_000_000u128, "lease_id": lease_id,
                    "lease_ttl_refreshed": false}),
        );
        seq += 1;
        msgs.extend(read_window(&mut sess.reader, Duration::from_millis(400)));
    }
    let sent: Vec<&Value> = msgs.iter().filter(|m| m["type"] == "order_sent").collect();
    assert!(
        sent.is_empty(),
        "no new order_sent allowed after {}; saw message types {:?}",
        what,
        types_of(&msgs)
    );
    assert!(
        sess.child.try_wait().expect("try_wait").is_none(),
        "harness is expected to stay alive (fail-closed, waiting for a new lease) after {}",
        what
    );
}

#[test]
fn test_stop_path_6b_no_new_order_after_governor_not_ok() {
    let env = TestEnv::new();
    let orders = prepare_two_orders(&env);
    let orders_s = orders.to_str().unwrap().to_string();
    let mut sess = start_session(
        &env,
        "lease-6b",
        &["--synthetic-orders", &orders_s, "--rate-per-min", "20"],
        &[],
        false,
    );
    complete_first_order(&mut sess);
    send_json(
        &mut sess.stream,
        &json!({"type": "heartbeat", "seq": 4, "ts_ms": now_ms(), "governor_ok": false,
                "daily_remaining_wei": 1_000_000_000_000_000_000u128, "lease_id": "lease-6b",
                "lease_ttl_refreshed": false}),
    );
    assert_no_second_order(&mut sess, "lease-6b", false, "governor_ok=false");
    let _ = sess.child.kill();
    let _ = sess.child.wait();
}

#[test]
fn test_stop_path_7b_no_new_order_after_revoke_lease() {
    let env = TestEnv::new();
    let orders = prepare_two_orders(&env);
    let orders_s = orders.to_str().unwrap().to_string();
    let mut sess = start_session(
        &env,
        "lease-7b",
        &["--synthetic-orders", &orders_s, "--rate-per-min", "20"],
        &[],
        false,
    );
    complete_first_order(&mut sess);
    send_json(
        &mut sess.stream,
        &json!({"type": "revoke_lease", "seq": 4, "ts_ms": now_ms(), "lease_id": "lease-7b",
                "reason": "risk_limit_hit"}),
    );
    assert_no_second_order(&mut sess, "lease-7b", true, "revoke_lease");
    let _ = sess.child.kill();
    let _ = sess.child.wait();
}

// Row 5b: bridge disconnect. The bridge is gone, so halted{reason} cannot be flushed to it; the
// halt must still be recorded durably (events.jsonl) and the process must exit non-zero.
#[test]
fn test_stop_path_5b_bridge_disconnect() {
    let env = TestEnv::new();
    let mut sess = start_session(&env, "lease-5b", &["--halt-on-disconnect"], &[], false);
    // let the heartbeat land, then drop the bridge connection
    std::thread::sleep(Duration::from_millis(200));
    drop(sess.reader);
    drop(sess.stream);
    let deadline = Instant::now() + Duration::from_secs(10);
    let status = loop {
        if let Some(st) = sess.child.try_wait().expect("try_wait") {
            break st;
        }
        assert!(Instant::now() < deadline, "harness did not exit within 10 s of bridge disconnect");
        std::thread::sleep(Duration::from_millis(50));
    };
    assert_eq!(status.code(), Some(1), "bridge disconnect must exit 1, got {:?}", status);
    let events = std::fs::read_to_string(env.state_dir.join("events.jsonl")).unwrap_or_default();
    assert!(
        events.contains("BRIDGE_DISCONNECTED"),
        "halt reason must be recorded in events.jsonl; file was: {}",
        events.chars().take(400).collect::<String>()
    );
}

// Row 9b: JOURNAL_FULL through the real harness. Journal sized for exactly one order; the second
// order must be refused, the gate halted with JOURNAL_FULL, halted{} flushed, exit 1.
#[test]
fn test_stop_path_9b_journal_full_through_harness() {
    let env = TestEnv::new();
    let orders = prepare_two_orders(&env);
    let orders_s = orders.to_str().unwrap().to_string();
    let cap = (INTENT_V2_SLOT_SIZE * 2).to_string();
    let mut sess = start_session(
        &env,
        "lease-9b",
        &["--synthetic-orders", &orders_s, "--rate-per-min", "600", "--test-journal-capacity-bytes", &cap],
        &[],
        false,
    );
    complete_first_order(&mut sess);
    let msgs = collect_msgs(&mut sess.reader, &["halted"], Duration::from_secs(10));
    assert_eq!(msgs["halted"]["reason"], "JOURNAL_FULL");
    let status = sess.child.wait().expect("wait");
    assert_eq!(status.code(), Some(1), "JOURNAL_FULL must exit 1, got {:?}", status);
}

// Row 11b: SIGTERM while an order is in flight: halted{SIGTERM} flushed, the in-flight order is
// still tracked to its outcome, exit 143.
#[test]
fn test_stop_path_11b_sigterm_with_order_in_flight() {
    let env = TestEnv::new();
    let orders = env.prepare_synthetic_order();
    let orders_s = orders.to_str().unwrap().to_string();
    let mut sess = start_session(
        &env,
        "lease-11b",
        &["--synthetic-orders", &orders_s, "--synthetic-outcome-delay-ms", "1200"],
        &[],
        false,
    );
    let _sent = read_msg_of_type(&mut sess.reader, "order_sent", Duration::from_secs(10));
    unsafe { libc::kill(sess.child.id() as i32, libc::SIGTERM) };
    let msgs = collect_msgs(&mut sess.reader, &["halted", "order_outcome"], Duration::from_secs(15));
    assert_eq!(msgs["halted"]["reason"], "SIGTERM");
    assert_eq!(msgs["order_outcome"]["result"], "success", "in-flight order must be tracked to outcome");
    let status = sess.child.wait().expect("wait");
    assert_eq!(status.code(), Some(143), "got {:?}", status);
}

// ============================================================================
// P4d review item 2 (10b): any journal write failure halts with JOURNAL_WRITE_FAILED; the harness never
// moves on to the next order.
// ============================================================================

// Intent fdatasync fails on the FIRST order: halted{JOURNAL_WRITE_FAILED}, exit 1, no order_sent, and
// the second order is never attempted (the process is gone).
#[test]
fn test_stop_path_10b_journal_write_failure_on_commit_halts_and_does_not_continue() {
    let env = TestEnv::new();
    let orders = prepare_two_orders(&env);
    let orders_s = orders.to_str().unwrap().to_string();
    let mut sess = start_session(
        &env,
        "lease-10b",
        &["--synthetic-orders", &orders_s, "--rate-per-min", "600"],
        &[("RH_TEST_JOURNAL_FAIL_SYNC_AFTER", "0")],
        false,
    );
    let mut msgs = Vec::new();
    let mut halted: Option<Value> = None;
    let end = Instant::now() + Duration::from_secs(15);
    while halted.is_none() && Instant::now() < end {
        for m in read_window(&mut sess.reader, Duration::from_millis(500)) {
            if m["type"] == "halted" {
                halted = Some(m.clone());
            }
            msgs.push(m);
        }
    }
    let halted = halted.unwrap_or_else(|| panic!("no halted message; saw {:?}", types_of(&msgs)));
    let reason = halted["reason"].as_str().unwrap_or("");
    assert!(reason.starts_with("JOURNAL_WRITE_FAILED"), "halted reason: {}", reason);
    assert!(
        !msgs.iter().any(|m| m["type"] == "order_sent"),
        "no order_sent may be emitted for a non-durable intent: {:?}",
        types_of(&msgs)
    );
    let status = sess.child.wait().expect("wait");
    assert_eq!(status.code(), Some(1), "journal write failure must exit 1, got {:?}", status);
}

// Intent succeeds (sync call #1), the OUTCOME fdatasync then fails: the gate halts with
// JOURNAL_WRITE_FAILED and the process exits 1 (the in-flight slot is not silently left dangling
// with a live process).
#[test]
fn test_stop_path_10b_journal_write_failure_on_outcome_halts() {
    let env = TestEnv::new();
    let orders = prepare_two_orders(&env);
    let orders_s = orders.to_str().unwrap().to_string();
    let mut sess = start_session(
        &env,
        "lease-10b2",
        &["--synthetic-orders", &orders_s, "--rate-per-min", "600", "--synthetic-outcome-delay-ms", "800"],
        &[("RH_TEST_JOURNAL_FAIL_SYNC_AFTER", "1")],
        false,
    );
    let _sent = read_msg_of_type(&mut sess.reader, "order_sent", Duration::from_secs(10));
    let msgs = collect_msgs(&mut sess.reader, &["halted"], Duration::from_secs(15));
    let reason = msgs["halted"]["reason"].as_str().unwrap_or("").to_string();
    assert!(reason.starts_with("JOURNAL_WRITE_FAILED"), "halted reason: {}", reason);
    let t_halted = Instant::now();
    let status = sess.child.wait().expect("wait");
    assert_eq!(status.code(), Some(1), "got {:?}", status);
    assert!(
        t_halted.elapsed() <= Duration::from_secs(3),
        "10d: exit must follow `halted` within 3 s (was {:?}; ~10 s means only the drain backstop ended it)",
        t_halted.elapsed()
    );
}

// ============================================================================
// P4d review items 3 / 4 (10c, 10d): SIGTERM/SIGINT race, exit backstop, exit time, stage matrix.
// ============================================================================

/// Spawns a harness (no session handshake) on `env.state_dir`, connects and returns (child, guard, reader, hello).
fn spawn_and_read_hello(
    env: &TestEnv,
    extra_args: &[&str],
    envs: &[(&str, &str)],
    pipe_stderr: bool,
) -> (std::process::Child, ChildGuard, UnixStream, BufReader<UnixStream>, Value) {
    let mut cmd = Command::new(get_harness_bin());
    cmd.arg("--ctl-sock")
        .arg(&env.sock_path)
        .arg("--state-dir")
        .arg(&env.state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--mock-rpc-addr")
        .arg(&env.mock_rpc_addr);
    for a in extra_args {
        cmd.arg(a);
    }
    for (k, v) in envs {
        cmd.env(k, v);
    }
    if pipe_stderr {
        cmd.stderr(Stdio::piped());
    }
    let child = cmd.spawn().expect("spawn harness");
    let guard = ChildGuard::arm(child.id(), STOP_TEST_DEADLINE_S);
    env.wait_for_socket(Duration::from_secs(20)); // 64 MiB journal prezero can be slow on a loaded host
    // the socket path appears at bind(); listen() follows a moment later: retry briefly
    let mut stream = None;
    for _ in 0..100 {
        match UnixStream::connect(&env.sock_path) {
            Ok(s) => {
                stream = Some(s);
                break;
            }
            Err(_) => std::thread::sleep(Duration::from_millis(20)),
        }
    }
    let stream = stream.expect("connect UDS (retried 2 s)");
    let mut reader = BufReader::new(stream.try_clone().expect("clone stream"));
    let hello = read_msg_of_type(&mut reader, "hello", Duration::from_secs(5));
    (child, guard, stream, reader, hello)
}

fn grant_and_heartbeat(stream: &mut UnixStream, reader: &mut BufReader<UnixStream>, lease: &str, local_nonce: u64) {
    send_json(
        stream,
        &json!({
            "type": "grant_lease", "seq": 1, "ts_ms": now_ms(), "lease_id": lease,
            "max_orders": 3, "max_spend_wei": 10_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128, "ttl_s": 60,
            "nonce_expected": local_nonce
        }),
    );
    let _ = read_msg_of_type(reader, "lease_ack", Duration::from_secs(5));
    send_json(
        stream,
        &json!({
            "type": "heartbeat", "seq": 2, "ts_ms": now_ms(), "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128, "lease_id": lease,
            "lease_ttl_refreshed": true
        }),
    );
}

// 10c: the signal thread must HALT FIRST and stop SECOND. With a 400 ms gap between the two steps the
// main loop (polling `running` every 20 ms) would, in the wrong order, see running==false while the
// gate is not yet halted and exit without `halted`. Required: halted{SIGTERM} delivered, exit 143.
#[test]
fn test_stop_path_10c_sigterm_halts_before_stopping_main_loop() {
    let env = TestEnv::new();
    let (mut child, _guard, _stream, mut reader, _hello) =
        spawn_and_read_hello(&env, &[], &[("RH_TEST_SIGNAL_GAP_MS", "400")], false);
    unsafe { libc::kill(child.id() as i32, libc::SIGTERM) };
    let halted = read_msg_of_type(&mut reader, "halted", Duration::from_secs(5));
    assert_eq!(halted["reason"], "SIGTERM", "halted reason must be SIGTERM (not a fallback reason)");
    let status = child.wait().expect("wait");
    assert_eq!(status.code(), Some(143), "got {:?}", status);
}

// 10c: the exit backstop is armed by the signal thread. The main thread is blocked forever right after the
// intent became durable (RH_TEST_PAUSE_AFTER_INTENT_BEFORE_SEND loops); SIGTERM must still deliver
// `halted` quickly and terminate the process (143) within the 10 s halt backstop - never hang.
#[test]
fn test_stop_path_10c_sigterm_with_blocked_main_thread_exits_via_backstop() {
    let env = TestEnv::new();
    let orders = env.prepare_synthetic_order();
    let orders_s = orders.to_str().unwrap().to_string();
    let (mut child, _guard, mut stream, mut reader, hello) = spawn_and_read_hello(
        &env,
        &["--synthetic-orders", &orders_s],
        &[("RH_TEST_PAUSE_AFTER_INTENT_BEFORE_SEND", "1")],
        true,
    );
    let local_nonce = hello["local_nonce"].as_u64().unwrap_or(0);
    grant_and_heartbeat(&mut stream, &mut reader, "lease-10c-bk", local_nonce);
    wait_stderr_marker(&mut child, "RH_TEST: INTENT_DURABLE_BEFORE_SEND", Duration::from_secs(10));
    let t_sig = Instant::now();
    unsafe { libc::kill(child.id() as i32, libc::SIGTERM) };
    let halted = read_msg_of_type(&mut reader, "halted", Duration::from_secs(5));
    let halted_after = t_sig.elapsed();
    assert_eq!(halted["reason"], "SIGTERM");
    assert!(halted_after < Duration::from_secs(2), "halted delivered in {:?}", halted_after);
    let status = child.wait().expect("wait");
    let exit_after = t_sig.elapsed();
    assert_eq!(status.code(), Some(143), "backstop exit code, got {:?}", status);
    assert!(exit_after < Duration::from_secs(13), "backstop must fire within ~10 s, took {:?}", exit_after);
}
// 10d: normal (non-backstop) path: the process exits <= 3 s after `halted` (distinguishes the real shutdown
// from the 10 s backstop).
#[test]
fn test_stop_path_10d_exit_within_3s_after_halted_sigterm_and_sigint() {
    for (sig, name, code) in [(libc::SIGTERM, "SIGTERM", 143), (libc::SIGINT, "SIGINT", 1)] {
        let env = TestEnv::new();
        let (mut child, _guard, mut stream, mut reader, hello) = spawn_and_read_hello(&env, &[], &[], false);
        grant_and_heartbeat(&mut stream, &mut reader, "lease-10d", hello["local_nonce"].as_u64().unwrap_or(0));
        unsafe { libc::kill(child.id() as i32, sig) };
        let halted = read_msg_of_type(&mut reader, "halted", Duration::from_secs(5));
        let t_halted = Instant::now();
        assert_eq!(halted["reason"], name);
        let status = child.wait().expect("wait");
        let after = t_halted.elapsed();
        assert!(after <= Duration::from_secs(3), "{name}: exit {:?} after halted (> 3 s means only the backstop ended it)", after);
        assert_eq!(status.code(), Some(code), "{name}: got {:?}", status);
    }
}

// 10d: stop between reserve and commit (SIGTERM / SIGINT): no order_sent, nonce unchanged, journal has no
// open order, restart reports local_nonce unchanged.
#[test]
fn test_stop_path_10d_signal_between_reserve_and_commit_no_order_sent_nonce_unchanged() {
    for (sig, name) in [(libc::SIGTERM, "SIGTERM"), (libc::SIGINT, "SIGINT")] {
        let env = TestEnv::new();
        let orders = env.prepare_synthetic_order();
        let orders_s = orders.to_str().unwrap().to_string();
        let (mut child, _guard, mut stream, mut reader, hello) = spawn_and_read_hello(
            &env,
            &["--synthetic-orders", &orders_s],
            &[("RH_TEST_HOOK_BEFORE_COMMIT", "1"), ("RH_TEST_PAUSE_BEFORE_COMMIT_MS", "800")],
            true,
        );
        let nonce0 = hello["local_nonce"].as_u64().unwrap_or(0);
        grant_and_heartbeat(&mut stream, &mut reader, "lease-10d-rc", nonce0);
        wait_stderr_marker(&mut child, "RH_TEST: BEFORE_COMMIT", Duration::from_secs(10));
        unsafe { libc::kill(child.id() as i32, sig) };
        let mut msgs = Vec::new();
        let mut halted = None;
        let end = Instant::now() + Duration::from_secs(10);
        while halted.is_none() && Instant::now() < end {
            for m in read_window(&mut reader, Duration::from_millis(300)) {
                if m["type"] == "halted" {
                    halted = Some(m.clone());
                }
                msgs.push(m);
            }
        }
        assert_eq!(halted.expect("halted")["reason"], name);
        assert!(!msgs.iter().any(|m| m["type"] == "order_sent"), "{name}: no order_sent: {:?}", types_of(&msgs));
        let _ = child.wait();
        drop(stream);
        let _ = std::fs::remove_file(&env.sock_path);
        let journal = PresendJournal::open(&env.state_dir.join("presend_intent.bin")).expect("open journal");
        assert_eq!(journal.recover_open_orders().unwrap().len(), 0, "{name}: nothing may be open");
        drop(journal);
        // restart: local_nonce unchanged
        let (mut child2, _g2, _s2, _r2, hello2) = spawn_and_read_hello(&env, &[], &[], false);
        assert_eq!(hello2["local_nonce"].as_u64(), Some(nonce0), "{name}: nonce must be unchanged after restart");
        assert_eq!(hello2["open_orders"].as_array().map(|a| a.len()), Some(0));
        let _ = child2.kill();
        let _ = child2.wait();
    }
}

// 10d: SIGTERM / SIGINT AFTER commit (intent durable, send paused): halted delivered, in-flight order is
// settled as not_included by the post-commit stop path, process exits (143 / 1) and the journal has no
// open order.
#[test]
fn test_stop_path_10d_signal_after_commit_settles_order_and_halts() {
    for (sig, name, code) in [(libc::SIGTERM, "SIGTERM", 143), (libc::SIGINT, "SIGINT", 1)] {
        let env = TestEnv::new();
        let orders = env.prepare_synthetic_order();
        let orders_s = orders.to_str().unwrap().to_string();
        let (mut child, _guard, mut stream, mut reader, hello) = spawn_and_read_hello(
            &env,
            &["--synthetic-orders", &orders_s],
            &[("RH_TEST_HOOK_AFTER_COMMIT_BEFORE_SEND", "1"), ("RH_TEST_PAUSE_AFTER_COMMIT_MS", "800")],
            true,
        );
        grant_and_heartbeat(&mut stream, &mut reader, "lease-10d-ac", hello["local_nonce"].as_u64().unwrap_or(0));
        wait_stderr_marker(&mut child, "RH_TEST: AFTER_COMMIT_BEFORE_SEND", Duration::from_secs(10));
        unsafe { libc::kill(child.id() as i32, sig) };
        let got = collect_msgs(&mut reader, &["halted", "order_outcome"], Duration::from_secs(15));
        assert_eq!(got["halted"]["reason"], name);
        assert_eq!(got["order_outcome"]["result"], "not_included", "{name}: unsent order must be settled not_included");
        let status = child.wait().expect("wait");
        assert_eq!(status.code(), Some(code), "{name}: got {:?}", status);
        let journal = PresendJournal::open(&env.state_dir.join("presend_intent.bin")).expect("open journal");
        assert_eq!(journal.recover_open_orders().unwrap().len(), 0, "{name}: outcome journaled, nothing open");
    }
}

// ============================================================================
// 10e (R2): restart after SIGKILL with an unbroadcast intent in the journal reconciles BEFORE any lease
// can be granted: hello.armed=false and a bridge grant_lease is refused (no lease_ack for it).
// ============================================================================
#[test]
fn test_stop_path_10e_restart_with_unbroadcast_intent_refuses_lease_grant() {
    let env = TestEnv::new();
    let orders = env.prepare_synthetic_order();
    let orders_s = orders.to_str().unwrap().to_string();
    let (mut child, _g, mut stream, mut reader, hello) = spawn_and_read_hello(
        &env,
        &["--synthetic-orders", &orders_s],
        &[("RH_TEST_PAUSE_AFTER_INTENT_BEFORE_SEND", "1")],
        true,
    );
    grant_and_heartbeat(&mut stream, &mut reader, "lease-10e-a", hello["local_nonce"].as_u64().unwrap_or(0));
    wait_stderr_marker(&mut child, "RH_TEST: INTENT_DURABLE_BEFORE_SEND", Duration::from_secs(10));
    unsafe { libc::kill(child.id() as i32, libc::SIGKILL) };
    let _ = child.wait();
    drop(stream);
    drop(reader);
    let _ = std::fs::remove_file(&env.sock_path);

    let (mut child2, _g2, mut stream2, mut reader2, hello2) = spawn_and_read_hello(&env, &[], &[], false);
    assert_eq!(hello2["open_orders"].as_array().map(|a| a.len()), Some(1), "unbroadcast intent is reported open");
    assert_eq!(hello2["armed"], false, "R2: halted after reconciliation");
    send_json(
        &mut stream2,
        &json!({
            "type": "grant_lease", "seq": 1, "ts_ms": now_ms(), "lease_id": "lease-10e-b",
            "max_orders": 3, "max_spend_wei": 10_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128, "ttl_s": 60,
            "nonce_expected": hello2["local_nonce"].as_u64().unwrap_or(0)
        }),
    );
    let msgs = read_window(&mut reader2, Duration::from_secs(2));
    let granted: Vec<&Value> = msgs
        .iter()
        .filter(|m| m["type"] == "lease_ack" && m["lease_id"] == "lease-10e-b")
        .collect();
    assert!(
        granted.is_empty(),
        "a halted (unreconciled) gate must not grant a lease; saw {:?}",
        types_of(&msgs)
    );
    let _ = child2.kill();
    let _ = child2.wait();
}
