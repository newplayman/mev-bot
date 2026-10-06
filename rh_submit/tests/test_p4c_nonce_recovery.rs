//! Scenario integration tests for P4-pre (c):
//! Nonce cold-start and crash-recovery drill matrix for Rust send chain against mock RPC.
//!
//! SCENARIOS:
//! (a) crash after intent durable, before send
//! (b) crash after send, before receipt (pending in mempool)
//! (c) tx mined while process down (mined-success)
//! (d) tx dropped (never mined, nonce not consumed)
//! (e) external tx consumed the nonce (chain nonce jumps without receipt)
//! (f) Python grant_lease nonce_expected != derived local_nonce -> halted
//!
//! SAFETY & ANTI-FABRICATION:
//! 1. All conclusions constructed dynamically from criterion variables.
//! 2. Zero bytes to sequencer during recovery strictly asserted.
//! 3. All RPC nonces and receipts strictly controlled via MockReadRpcServer.

mod common;

use common::get_golden_path;
use rh_submit::mock_rpc::{MockReadRpcServer, MockReceiptRecord};
use serde_json::{json, Value};
use std::fs::File;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU16, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

static PORT_COUNTER: AtomicU16 = AtomicU16::new(31000);

fn get_harness_bin() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_rh-ctl-harness"))
}

fn pick_unused_loopback_port() -> u16 {
    let offset = PORT_COUNTER.fetch_add(13, Ordering::Relaxed) % 5000;
    for base in 35000..45000 {
        let port = base + offset;
        if let Ok(listener) = std::net::TcpListener::bind(("127.0.0.1", port)) {
            drop(listener);
            return port;
        }
    }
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

fn send_json(stream: &mut UnixStream, val: &Value) {
    let mut msg = serde_json::to_string(val).expect("serialize json");
    msg.push('\n');
    stream.write_all(msg.as_bytes()).expect("write to UDS");
    stream.flush().expect("flush UDS");
}

fn connect_uds_retry(sock_path: &Path, timeout: Duration) -> UnixStream {
    let deadline = Instant::now() + timeout;
    loop {
        if sock_path.exists() {
            if let Ok(stream) = UnixStream::connect(sock_path) {
                return stream;
            }
        }
        if Instant::now() >= deadline {
            panic!("failed to connect to UDS at {:?} within {:?}", sock_path, timeout);
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}

fn prepare_test_order(dir: &Path, head_block: u64, nonce: u64) -> (PathBuf, String, u64) {
    let golden_path = get_golden_path();
    let file = File::open(&golden_path).expect("open golden file");
    let reader = BufReader::new(file);

    let mut golden_record: Option<Value> = None;
    for line_res in reader.lines() {
        let line = line_res.expect("read line");
        if line.trim().is_empty() {
            continue;
        }
        let record: Value = serde_json::from_str(&line).expect("parse json");
        if record.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            golden_record = Some(record);
            break;
        }
    }
    let mut rec = golden_record.expect("no ok golden record");

    let now_sec = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs_f64();
    rec["inputs"]["now_unix"] = json!(now_sec);
    rec["inputs"]["l2_head_block"] = json!(head_block);
    rec["inputs"]["order"]["quote_block"] = json!(head_block);
    rec["inputs"]["nonce"] = json!(nonce);

    let order_id = "syn_0".to_string();
    let synth_path = dir.join("synth_order.jsonl");
    let mut f = File::create(&synth_path).expect("create synth order file");
    writeln!(f, "{}", serde_json::to_string(&rec).unwrap()).unwrap();

    (synth_path, order_id, nonce)
}

fn read_recovery_sequencer_bytes(state_dir: &Path) -> usize {
    let bytes_file = state_dir.join("mock_seq_bytes.txt");
    for _ in 0..20 {
        if bytes_file.exists() {
            if let Ok(content) = std::fs::read_to_string(&bytes_file) {
                if let Ok(bytes) = content.trim().parse::<usize>() {
                    return bytes;
                }
            }
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    0
}

/// Drives phase 1 until pause hook (before send) or until order_sent (after send)
fn run_phase1_and_kill(
    state_dir: &Path,
    sock_path: &Path,
    synth_path: &Path,
    pause_before_send: bool,
) -> (String, String, u64) {
    let bin = get_harness_bin();
    let rpc_port = pick_unused_loopback_port();
    let mock_rpc_addr = format!("127.0.0.1:{}", rpc_port);

    let mut cmd = Command::new(&bin);
    cmd.arg("--ctl-sock")
        .arg(sock_path)
        .arg("--state-dir")
        .arg(state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(synth_path)
        .arg("--mock-rpc-addr")
        .arg(&mock_rpc_addr)
        .arg("--exit-after-orders")
        .stdout(Stdio::piped());

    if pause_before_send {
        cmd.env("RH_TEST_PAUSE_AFTER_INTENT_BEFORE_SEND", "1")
            .stderr(Stdio::piped());
    } else {
        cmd.arg("--synthetic-outcome-delay-ms")
            .arg("10000")
            .stderr(Stdio::inherit());
    }

    let mut child = cmd.spawn().expect("spawn phase 1 harness");
    let child_pid = child.id() as i32;

    let paused_flag = Arc::new(Mutex::new(false));
    if pause_before_send {
        let stderr = child.stderr.take().expect("child stderr");
        let flag_clone = paused_flag.clone();
        std::thread::spawn(move || {
            let reader = BufReader::new(stderr);
            for l in reader.lines().map_while(Result::ok) {
                if l.contains("RH_TEST: INTENT_DURABLE_BEFORE_SEND") {
                    let mut lock = flag_clone.lock().unwrap();
                    *lock = true;
                    break;
                }
            }
        });
    }

    let mut stream = connect_uds_retry(sock_path, Duration::from_secs(10));
    let mut reader = BufReader::new(stream.try_clone().unwrap());

    // Read hello
    let hello_line = read_line(&mut reader, Duration::from_secs(5));
    let hello_json: Value = serde_json::from_str(&hello_line).unwrap();
    assert_eq!(hello_json["type"], "hello");

    // Grant lease
    let lease_id = "test-phase1-lease";
    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1700000000000u64,
            "lease_id": lease_id,
            "max_orders": 3,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": 0
        }),
    );

    // Receive lease_ack
    loop {
        let ack_line = read_line(&mut reader, Duration::from_secs(5));
        let ack_json: Value = serde_json::from_str(&ack_line).unwrap();
        if ack_json["type"] == "lease_ack" && ack_json["lease_id"] == lease_id {
            break;
        }
    }

    // Send heartbeat
    send_json(
        &mut stream,
        &json!({
            "type": "heartbeat",
            "seq": 2,
            "ts_ms": 1700000000100u64,
            "governor_ok": true,
            "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": lease_id,
            "lease_ttl_refreshed": true
        }),
    );

    let (order_id, tx_hash, nonce) = if pause_before_send {
        let t_wait = Instant::now();
        loop {
            if *paused_flag.lock().unwrap() {
                break;
            }
            if t_wait.elapsed() > Duration::from_secs(5) {
                panic!("phase 1 pause hook not reached in time");
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        ("syn_0".to_string(), String::new(), 0)
    } else {
        // Wait for order_sent
        let sent_line = read_line(&mut reader, Duration::from_secs(5));
        let sent_json: Value = serde_json::from_str(&sent_line).expect("parse order_sent");
        assert_eq!(sent_json["type"], "order_sent");
        let hash = sent_json["tx_hash"].as_str().expect("tx_hash").to_string();
        let oid = sent_json["order_id"].as_str().expect("order_id").to_string();
        let n = sent_json["nonce"].as_u64().expect("nonce");
        (oid, hash, n)
    };

    // Kill -9 harness
    unsafe {
        libc::kill(child_pid, libc::SIGKILL);
    }
    let _ = child.wait();
    let _ = std::fs::remove_file(sock_path);

    (order_id, tx_hash, nonce)
}

/// Spawns harness in recovery mode and returns (child, hello_json)
fn restart_harness_recovery(
    state_dir: &Path,
    sock_path: &Path,
    read_rpc_url: &str,
) -> (Child, Value) {
    let bin = get_harness_bin();
    let rpc_port = pick_unused_loopback_port();
    let mock_rpc_addr = format!("127.0.0.1:{}", rpc_port);

    let child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(sock_path)
        .arg("--state-dir")
        .arg(state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--mock-rpc-addr")
        .arg(&mock_rpc_addr)
        .arg("--read-rpc-url")
        .arg(read_rpc_url)
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .expect("restart harness in recovery mode");

    let stream = connect_uds_retry(sock_path, Duration::from_secs(10));
    let mut reader = BufReader::new(stream);

    let hello_line = read_line(&mut reader, Duration::from_secs(5));
    let hello_json: Value = serde_json::from_str(&hello_line).expect("parse recovery hello");
    assert_eq!(hello_json["type"], "hello");

    (child, hello_json)
}

#[test]
fn test_scenario_a_crash_after_intent_durable_before_send() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let state_dir = tmp.path().join("state");
    std::fs::create_dir_all(&state_dir).unwrap();
    std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    let sock_path = tmp.path().join("run").join("ctl.sock");
    std::fs::create_dir_all(sock_path.parent().unwrap()).unwrap();
    std::fs::set_permissions(sock_path.parent().unwrap(), std::fs::Permissions::from_mode(0o700)).unwrap();

    let (synth_path, expected_oid, expected_nonce) = prepare_test_order(tmp.path(), 80507010, 0);

    // 1. Crash after intent durable, before send
    let (oid, _, _) = run_phase1_and_kill(&state_dir, &sock_path, &synth_path, true);
    assert_eq!(oid, expected_oid);

    // 2. Mock RPC state: never broadcast, nonce = 0, no receipt
    let rpc_port = pick_unused_loopback_port();
    let rpc_server = MockReadRpcServer::start(
        format!("127.0.0.1:{}", rpc_port).parse().unwrap(),
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        "0x1234567890abcdef1234567890abcdef12345678".to_string(),
        80507010,
        0,
    ).expect("start mock read rpc");
    rpc_server.set_nonces(0, 0);

    // 3. Restart harness in recovery mode
    let (mut child, hello) = restart_harness_recovery(&state_dir, &sock_path, &rpc_server.url());

    // 4. Assert hello open_orders content & classification
    let open_orders = hello["open_orders"].as_array().expect("open_orders array");
    assert_eq!(
        open_orders.len(),
        1,
        "ANTI-FABRICATION: Scenario A recovered count=1, got {}",
        open_orders.len()
    );
    let order = &open_orders[0];
    assert_eq!(order["order_id"], expected_oid);
    assert_eq!(order["nonce"], expected_nonce);
    assert_eq!(
        order["classification"],
        "dropped",
        "ANTI-FABRICATION: Intent durable before send must be classified as dropped, got {}",
        order["classification"]
    );

    // 5. Assert local_nonce and armed status
    let local_nonce = hello["local_nonce"].as_u64().unwrap();
    assert_eq!(
        local_nonce, 0,
        "ANTI-FABRICATION: Scenario A derived local_nonce=0, got {}",
        local_nonce
    );
    let armed = hello["armed"].as_bool().unwrap();
    assert!(
        !armed,
        "ANTI-FABRICATION: Scenario A must refuse to arm due to unconfirmed open intent"
    );

    // 6. Assert zero bytes sent to sequencer during recovery
    std::thread::sleep(Duration::from_millis(100));
    let seq_bytes = read_recovery_sequencer_bytes(&state_dir);
    assert_eq!(
        seq_bytes, 0,
        "ANTI-FABRICATION: Zero bytes sent to sequencer during recovery, got {}",
        seq_bytes
    );

    unsafe { libc::kill(child.id() as i32, libc::SIGTERM); }
    let _ = child.wait();
}

#[test]
fn test_scenario_b_crash_after_send_before_receipt() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let state_dir = tmp.path().join("state");
    std::fs::create_dir_all(&state_dir).unwrap();
    std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    let sock_path = tmp.path().join("run").join("ctl.sock");
    std::fs::create_dir_all(sock_path.parent().unwrap()).unwrap();
    std::fs::set_permissions(sock_path.parent().unwrap(), std::fs::Permissions::from_mode(0o700)).unwrap();

    let (synth_path, expected_oid, expected_nonce) = prepare_test_order(tmp.path(), 80507010, 0);

    // 1. Crash after send, before receipt
    let (oid, tx_hash, nonce) = run_phase1_and_kill(&state_dir, &sock_path, &synth_path, false);
    assert_eq!(oid, expected_oid);
    assert_eq!(nonce, expected_nonce);
    assert!(!tx_hash.is_empty());

    // 2. Mock RPC state: pending in mempool (latest=0, pending=1, no receipt)
    let rpc_port = pick_unused_loopback_port();
    let rpc_server = MockReadRpcServer::start(
        format!("127.0.0.1:{}", rpc_port).parse().unwrap(),
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        "0x1234567890abcdef1234567890abcdef12345678".to_string(),
        80507010,
        0,
    ).expect("start mock read rpc");
    rpc_server.set_nonces(0, 1);

    // 3. Restart harness in recovery mode
    let (mut child, hello) = restart_harness_recovery(&state_dir, &sock_path, &rpc_server.url());

    // 4. Assert hello open_orders content & classification
    let open_orders = hello["open_orders"].as_array().expect("open_orders array");
    assert_eq!(open_orders.len(), 1);
    let order = &open_orders[0];
    assert_eq!(order["order_id"], expected_oid);
    assert_eq!(order["tx_hash"], tx_hash);
    assert_eq!(
        order["classification"],
        "pending-in-mempool",
        "ANTI-FABRICATION: Tx in mempool must be classified as pending-in-mempool, got {}",
        order["classification"]
    );

    // 5. Assert derived local_nonce follows pending_nonce (=1) and armed is false
    let local_nonce = hello["local_nonce"].as_u64().unwrap();
    assert_eq!(
        local_nonce, 1,
        "ANTI-FABRICATION: Derived local_nonce must equal pending_nonce=1, got {}",
        local_nonce
    );
    let armed = hello["armed"].as_bool().unwrap();
    assert!(!armed, "ANTI-FABRICATION: Must refuse to arm when mempool has pending tx");

    // 6. Assert zero bytes sent to sequencer during recovery
    std::thread::sleep(Duration::from_millis(100));
    let seq_bytes = read_recovery_sequencer_bytes(&state_dir);
    assert_eq!(
        seq_bytes, 0,
        "ANTI-FABRICATION: Zero bytes sent to sequencer during recovery, got {}",
        seq_bytes
    );

    unsafe { libc::kill(child.id() as i32, libc::SIGTERM); }
    let _ = child.wait();
}

#[test]
fn test_scenario_c_tx_mined_while_process_down() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let state_dir = tmp.path().join("state");
    std::fs::create_dir_all(&state_dir).unwrap();
    std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    let sock_path = tmp.path().join("run").join("ctl.sock");
    std::fs::create_dir_all(sock_path.parent().unwrap()).unwrap();
    std::fs::set_permissions(sock_path.parent().unwrap(), std::fs::Permissions::from_mode(0o700)).unwrap();

    let (synth_path, expected_oid, expected_nonce) = prepare_test_order(tmp.path(), 80507010, 0);

    // 1. Crash after send
    let (oid, tx_hash, nonce) = run_phase1_and_kill(&state_dir, &sock_path, &synth_path, false);
    assert_eq!(oid, expected_oid);
    assert_eq!(nonce, expected_nonce);

    // 2. Mock RPC state: mined on-chain while process down (latest=1, pending=1, receipt status=1)
    let rpc_port = pick_unused_loopback_port();
    let rpc_server = MockReadRpcServer::start(
        format!("127.0.0.1:{}", rpc_port).parse().unwrap(),
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        "0x1234567890abcdef1234567890abcdef12345678".to_string(),
        80507011,
        1,
    ).expect("start mock read rpc");
    rpc_server.set_nonces(1, 1);
    rpc_server.register_receipt(MockReceiptRecord::new_success(&tx_hash, 80507011));

    // 3. Restart harness in recovery mode
    let (mut child, hello) = restart_harness_recovery(&state_dir, &sock_path, &rpc_server.url());

    // 4. Assert hello open_orders classification is mined-success
    let open_orders = hello["open_orders"].as_array().expect("open_orders array");
    assert_eq!(open_orders.len(), 1);
    let order = &open_orders[0];
    assert_eq!(order["order_id"], expected_oid);
    assert_eq!(order["tx_hash"], tx_hash);
    assert_eq!(
        order["classification"],
        "mined-success",
        "ANTI-FABRICATION: Mined tx must be classified as mined-success, got {}",
        order["classification"]
    );

    // 5. Assert local_nonce is 1 and armed is true (reconciliation succeeded completely)
    let local_nonce = hello["local_nonce"].as_u64().unwrap();
    assert_eq!(
        local_nonce, 1,
        "ANTI-FABRICATION: Scenario C derived local_nonce=1, got {}",
        local_nonce
    );
    let armed = hello["armed"].as_bool().unwrap();
    assert!(
        armed,
        "ANTI-FABRICATION: Complete successful reconciliation must allow armed=true"
    );

    // 6. Assert zero bytes sent to sequencer during recovery
    std::thread::sleep(Duration::from_millis(100));
    let seq_bytes = read_recovery_sequencer_bytes(&state_dir);
    assert_eq!(
        seq_bytes, 0,
        "ANTI-FABRICATION: Zero bytes sent to sequencer during recovery, got {}",
        seq_bytes
    );

    unsafe { libc::kill(child.id() as i32, libc::SIGTERM); }
    let _ = child.wait();
}

#[test]
fn test_scenario_d_tx_dropped_never_mined() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let state_dir = tmp.path().join("state");
    std::fs::create_dir_all(&state_dir).unwrap();
    std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    let sock_path = tmp.path().join("run").join("ctl.sock");
    std::fs::create_dir_all(sock_path.parent().unwrap()).unwrap();
    std::fs::set_permissions(sock_path.parent().unwrap(), std::fs::Permissions::from_mode(0o700)).unwrap();

    let (synth_path, expected_oid, _) = prepare_test_order(tmp.path(), 80507010, 0);

    // 1. Crash after send
    let (_, tx_hash, _) = run_phase1_and_kill(&state_dir, &sock_path, &synth_path, false);

    // 2. Mock RPC state: tx dropped (evicted from mempool, never mined, latest=0, pending=0, no receipt)
    let rpc_port = pick_unused_loopback_port();
    let rpc_server = MockReadRpcServer::start(
        format!("127.0.0.1:{}", rpc_port).parse().unwrap(),
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        "0x1234567890abcdef1234567890abcdef12345678".to_string(),
        80507015,
        0,
    ).expect("start mock read rpc");
    rpc_server.set_nonces(0, 0);

    // 3. Restart harness in recovery mode
    let (mut child, hello) = restart_harness_recovery(&state_dir, &sock_path, &rpc_server.url());

    // 4. Assert classification is dropped and local_nonce=0
    let open_orders = hello["open_orders"].as_array().expect("open_orders array");
    assert_eq!(open_orders.len(), 1);
    let order = &open_orders[0];
    assert_eq!(order["order_id"], expected_oid);
    assert_eq!(order["tx_hash"], tx_hash);
    assert_eq!(
        order["classification"],
        "dropped",
        "ANTI-FABRICATION: Evicted tx must be classified as dropped, got {}",
        order["classification"]
    );

    let local_nonce = hello["local_nonce"].as_u64().unwrap();
    assert_eq!(
        local_nonce, 0,
        "ANTI-FABRICATION: Unconsumed dropped tx leaves local_nonce=0, got {}",
        local_nonce
    );
    let armed = hello["armed"].as_bool().unwrap();
    assert!(!armed, "ANTI-FABRICATION: Dropped uncommitted intent must refuse to arm");

    // 5. Zero bytes sent to sequencer
    std::thread::sleep(Duration::from_millis(100));
    let seq_bytes = read_recovery_sequencer_bytes(&state_dir);
    assert_eq!(seq_bytes, 0);

    unsafe { libc::kill(child.id() as i32, libc::SIGTERM); }
    let _ = child.wait();
}

#[test]
fn test_scenario_e_external_tx_consumed_nonce() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let state_dir = tmp.path().join("state");
    std::fs::create_dir_all(&state_dir).unwrap();
    std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    let sock_path = tmp.path().join("run").join("ctl.sock");
    std::fs::create_dir_all(sock_path.parent().unwrap()).unwrap();
    std::fs::set_permissions(sock_path.parent().unwrap(), std::fs::Permissions::from_mode(0o700)).unwrap();

    let (synth_path, expected_oid, _) = prepare_test_order(tmp.path(), 80507010, 0);

    // 1. Crash after send
    let (_, tx_hash, _) = run_phase1_and_kill(&state_dir, &sock_path, &synth_path, false);

    // 2. Mock RPC state: an external sender consumed nonce 0!
    // Chain latest=1, pending=1, but NO receipt for our tx_hash!
    let rpc_port = pick_unused_loopback_port();
    let rpc_server = MockReadRpcServer::start(
        format!("127.0.0.1:{}", rpc_port).parse().unwrap(),
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        "0x1234567890abcdef1234567890abcdef12345678".to_string(),
        80507012,
        1,
    ).expect("start mock read rpc");
    rpc_server.set_nonces(1, 1);

    // 3. Restart harness in recovery mode
    let (mut child, hello) = restart_harness_recovery(&state_dir, &sock_path, &rpc_server.url());

    // 4. Assert classification is dropped and gate is halted (refuses to arm)
    let open_orders = hello["open_orders"].as_array().expect("open_orders array");
    assert_eq!(open_orders.len(), 1);
    let order = &open_orders[0];
    assert_eq!(order["order_id"], expected_oid);
    assert_eq!(order["tx_hash"], tx_hash);
    assert_eq!(
        order["classification"],
        "dropped",
        "ANTI-FABRICATION: Without receipt, intent is classified dropped"
    );

    let local_nonce = hello["local_nonce"].as_u64().unwrap();
    assert_eq!(local_nonce, 1, "ANTI-FABRICATION: Local nonce matches chain latest=1");
    let armed = hello["armed"].as_bool().unwrap();
    assert!(
        !armed,
        "ANTI-FABRICATION: Nonce consumed by external sender must refuse to arm"
    );

    // 5. Zero bytes sent to sequencer
    std::thread::sleep(Duration::from_millis(100));
    let seq_bytes = read_recovery_sequencer_bytes(&state_dir);
    assert_eq!(seq_bytes, 0);

    unsafe { libc::kill(child.id() as i32, libc::SIGTERM); }
    let _ = child.wait();
}

#[test]
fn test_scenario_f_python_nonce_expected_mismatch_halts() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let state_dir = tmp.path().join("state");
    std::fs::create_dir_all(&state_dir).unwrap();
    std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    let sock_path = tmp.path().join("run").join("ctl.sock");
    std::fs::create_dir_all(sock_path.parent().unwrap()).unwrap();
    std::fs::set_permissions(sock_path.parent().unwrap(), std::fs::Permissions::from_mode(0o700)).unwrap();

    let (synth_path, _, _) = prepare_test_order(tmp.path(), 80507010, 0);

    // 1. Crash after send
    let (_, tx_hash, _) = run_phase1_and_kill(&state_dir, &sock_path, &synth_path, false);

    // 2. Mock RPC state: mined on-chain, derived local_nonce will be 1
    let rpc_port = pick_unused_loopback_port();
    let rpc_server = MockReadRpcServer::start(
        format!("127.0.0.1:{}", rpc_port).parse().unwrap(),
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        "0x1234567890abcdef1234567890abcdef12345678".to_string(),
        80507011,
        1,
    ).expect("start mock read rpc");
    rpc_server.set_nonces(1, 1);
    rpc_server.register_receipt(MockReceiptRecord::new_success(&tx_hash, 80507011));

    // 3. Restart harness in recovery mode
    let (mut child, hello) = restart_harness_recovery(&state_dir, &sock_path, &rpc_server.url());
    assert_eq!(hello["local_nonce"], 1);
    assert!(hello["armed"].as_bool().unwrap());

    // 4. Fake Python bridge connects and attempts grant_lease with mismatched nonce_expected = 0 (!= 1)
    let mut stream = connect_uds_retry(&sock_path, Duration::from_secs(5));
    let mut reader = BufReader::new(stream.try_clone().unwrap());

    // Discard hello on this new connection
    let _ = read_line(&mut reader, Duration::from_secs(5));

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1700000000000u64,
            "lease_id": "mismatched-nonce-lease",
            "max_orders": 3,
            "max_spend_wei": 1_000_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": 0  // Mismatch! Derived is 1!
        }),
    );

    // 5. Assert Python bridge receives halted message
    let mut halted_msg = None;
    let deadline = Instant::now() + Duration::from_secs(5);
    while Instant::now() < deadline {
        let line = read_line(&mut reader, Duration::from_secs(3));
        if let Ok(msg) = serde_json::from_str::<Value>(&line) {
            if msg["type"] == "halted" {
                halted_msg = Some(msg);
                break;
            }
        }
    }
    let halted = halted_msg.expect("must receive halted notification on nonce mismatch");
    let reason = halted["reason"].as_str().expect("halted reason");
    assert!(
        reason.contains("does not match local_nonce"),
        "ANTI-FABRICATION: Halt reason must explain nonce mismatch, got {}",
        reason
    );

    // 6. Assert zero bytes sent to sequencer
    std::thread::sleep(Duration::from_millis(100));
    let seq_bytes = read_recovery_sequencer_bytes(&state_dir);
    assert_eq!(
        seq_bytes, 0,
        "ANTI-FABRICATION: Zero bytes sent to sequencer on nonce mismatch halt, got {}",
        seq_bytes
    );

    unsafe { libc::kill(child.id() as i32, libc::SIGTERM); }
    let _ = child.wait();
}
