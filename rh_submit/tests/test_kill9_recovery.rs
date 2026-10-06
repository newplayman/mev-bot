//! Tests kill -9 recovery for spec v0.4 T2a:
//! (a) after intent durable before send
//! (b) after send before outcome
//! Spawns harness binary, issues SIGKILL, restarts, asserts hello.open_orders and no resend.

mod common;

use common::{get_golden_path, golden_inputs, TEST_SIGNER_ADDRESS};
use rh_submit::mock_rpc::{MockReadRpcServer, MockReceiptRecord};
use serde_json::{json, Value};
use std::fs::File;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream;
use std::panic::{AssertUnwindSafe, catch_unwind, resume_unwind};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

fn get_harness_bin() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_rh-ctl-harness"))
}

static PORT_COUNTER: std::sync::atomic::AtomicU16 = std::sync::atomic::AtomicU16::new(100);

fn pick_unused_loopback_port() -> u16 {
    let offset = PORT_COUNTER.fetch_add(11, std::sync::atomic::Ordering::Relaxed) % 5000;
    for base in 45000..55000 {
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

fn connect_uds_retry(path: &Path) -> UnixStream {
    let deadline = Instant::now() + Duration::from_secs(5);
    loop {
        match UnixStream::connect(path) {
            Ok(stream) => return stream,
            Err(e)
                if e.kind() == std::io::ErrorKind::ConnectionRefused
                    && Instant::now() < deadline =>
            {
                std::thread::sleep(Duration::from_millis(10));
            }
            Err(e) => panic!("connect to UDS {}: {}", path.display(), e),
        }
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
    rec["inputs"] = golden_inputs(&rec["inputs"]);

    // Harness re-stamps synthetic orders with order_id = "syn_{idx}" (here idx = 0)
    let order_id = "syn_0".to_string();

    let synth_path = dir.join("synth_order.jsonl");
    let mut f = File::create(&synth_path).expect("create synth order file");
    writeln!(f, "{}", serde_json::to_string(&rec).unwrap()).unwrap();

    (synth_path, order_id, nonce)
}

/// Parses the harness `--test-seq-count-file` content "requests=N bytes=M".
fn read_seq_count(path: &Path) -> Option<(usize, usize)> {
    let txt = std::fs::read_to_string(path).ok()?;
    let mut reqs = None;
    let mut bytes = None;
    for part in txt.split_whitespace() {
        if let Some(v) = part.strip_prefix("requests=") {
            reqs = v.parse().ok();
        } else if let Some(v) = part.strip_prefix("bytes=") {
            bytes = v.parse().ok();
        }
    }
    Some((reqs?, bytes?))
}

/// Waits until the counter file exists and `pred(requests, bytes)` holds; panics on timeout.
fn wait_seq_count(path: &Path, what: &str, pred: impl Fn(usize, usize) -> bool) -> (usize, usize) {
    let t0 = Instant::now();
    loop {
        if let Some((r, b)) = read_seq_count(path)
            && pred(r, b)
        {
            return (r, b);
        }
        if t0.elapsed() > Duration::from_secs(10) {
            panic!("timeout waiting for sequencer counter: {} (last={:?})", what, read_seq_count(path));
        }
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// Asserts the mock sequencer counter stays at exactly (expected_reqs, expected_bytes) for `hold`.
fn assert_seq_count_unchanged(path: &Path, expected_reqs: usize, expected_bytes: usize, hold: Duration) {
    wait_seq_count(path, "counter file exists", |_, _| true);
    let t0 = Instant::now();
    while t0.elapsed() < hold {
        let (r, b) = read_seq_count(path).expect("counter file readable");
        assert_eq!(
            (r, b),
            (expected_reqs, expected_bytes),
            "restarted harness must NOT resend: sequencer saw requests={} bytes={}, expected requests={} bytes={}",
            r, b, expected_reqs, expected_bytes
        );
        std::thread::sleep(Duration::from_millis(10));
    }
}

fn read_matching_lease_ack(reader: &mut BufReader<UnixStream>, expected: Option<&str>) -> Value {
    let deadline = Instant::now() + Duration::from_secs(5);
    loop {
        assert!(
            Instant::now() < deadline,
            "timed out waiting for lease_ack {:?}",
            expected
        );
        let line = read_line(reader, Duration::from_secs(2));
        let msg: Value = serde_json::from_str(&line).expect("parse lease response");
        if msg["type"] == "lease_ack" {
            if let Some(lease_id) = expected {
                if msg["lease_id"] == lease_id {
                    return msg;
                }
            } else if msg["lease_id"].is_null() {
                return msg;
            }
        }
    }
}

#[test]
fn test_kill9_recovery_after_intent_durable_before_send() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let state_dir = tmp.path().join("state");
    std::fs::create_dir_all(&state_dir).expect("create state dir");
    std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    let sock_path = tmp.path().join("run").join("ctl.sock");
    std::fs::create_dir_all(sock_path.parent().unwrap()).unwrap();
    std::fs::set_permissions(sock_path.parent().unwrap(), std::fs::Permissions::from_mode(0o700)).unwrap();

    let (synth_path, expected_order_id, _expected_nonce) =
        prepare_test_order(tmp.path(), 80507010, 0);

    let seq_count_first = tmp.path().join("seq_count_first.txt");

    let rpc_port = pick_unused_loopback_port();
    let mock_rpc_addr = format!("127.0.0.1:{}", rpc_port);

    // 1. Spawn harness with RH_TEST_PAUSE_AFTER_INTENT_BEFORE_SEND=1
    let bin = get_harness_bin();
    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock_path)
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synth_path)
        .arg("--mock-rpc-addr")
        .arg(&mock_rpc_addr)
        .arg("--test-seq-count-file")
        .arg(&seq_count_first)
        .arg("--exit-after-orders")
        .env("RH_TEST_PAUSE_AFTER_INTENT_BEFORE_SEND", "1")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn harness");

    let child_pid = child.id() as i32;

    // Monitor child stderr to detect INTENT_DURABLE_BEFORE_SEND
    let stderr = child.stderr.take().expect("child stderr");
    let paused_flag = Arc::new(Mutex::new(false));
    let paused_flag_clone = paused_flag.clone();
    std::thread::spawn(move || {
        let reader = BufReader::new(stderr);
        for l in reader.lines().map_while(Result::ok) {
            if l.contains("RH_TEST: INTENT_DURABLE_BEFORE_SEND") {
                let mut lock = paused_flag_clone.lock().unwrap();
                *lock = true;
                break;
            }
        }
    });

    // Wait until UDS socket exists
    let t_wait = Instant::now();
    while !sock_path.exists() {
        if t_wait.elapsed() > Duration::from_secs(60) {
            panic!("harness socket not created");
        }
        std::thread::sleep(Duration::from_millis(20));
    }

    // Connect client to drive handshake
    let mut stream = UnixStream::connect(&sock_path).expect("connect to UDS");
    let mut reader = BufReader::new(stream.try_clone().unwrap());

    // Read hello
    let hello_line = read_line(&mut reader, Duration::from_secs(5));
    let hello_json: Value = serde_json::from_str(&hello_line).unwrap();
    assert_eq!(hello_json["type"], "hello");
    assert_eq!(hello_json["local_nonce"], 0);
    assert_eq!(hello_json["open_orders"].as_array().unwrap().len(), 0);

    // Grant lease
    let lease_id = "kill9-test-lease-a";
    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1700000000000u64,
            "lease_id": lease_id,
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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

    // Send heartbeat to trigger execution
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

    // Wait until child reaches the paused hook (intent durable on disk!)
    let t_pause = Instant::now();
    loop {
        if *paused_flag.lock().unwrap() {
            break;
        }
        if t_pause.elapsed() > Duration::from_secs(5) {
            panic!("harness did not reach intent durable pause point in time");
        }
        std::thread::sleep(Duration::from_millis(20));
    }

    // Point (a): intent durable, send_raw NOT executed -> the mock sequencer must have 0 bytes.
    wait_seq_count(&seq_count_first, "counter file exists before kill", |_, _| true);
    std::thread::sleep(Duration::from_millis(100));
    let (r0, b0) = read_seq_count(&seq_count_first).expect("counter");
    assert_eq!((r0, b0), (0, 0), "before send: sequencer must have received nothing");

    // 2. KILL -9: Process killed instantly right after intent durable, before send
    unsafe {
        libc::kill(child_pid, libc::SIGKILL);
    }
    let _ = child.wait();

    // Remove old stale socket file if left over
    let _ = std::fs::remove_file(&sock_path);

    // 3. Restart only for journal recovery. The unbroadcast intent must be rejected by R2.
    let mut restart_child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock_path)
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--mock-rpc-addr")
        .arg(&mock_rpc_addr)
        .arg("--test-seq-count-file")
        .arg(&seq_count_first)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("restart harness");

    let stderr = restart_child.stderr.take().expect("restart stderr");
    let restart_log = Arc::new(Mutex::new(String::new()));
    let restart_log_clone = restart_log.clone();
    let log_reader = std::thread::spawn(move || {
        for line in BufReader::new(stderr).lines().map_while(Result::ok) {
            restart_log_clone.lock().unwrap().push_str(&line);
            restart_log_clone.lock().unwrap().push('\n');
        }
    });
    let status = restart_child.wait().expect("wait for halted restart");
    log_reader.join().expect("join restart stderr reader");
    assert!(
        !status.success(),
        "unbroadcast intent restart must fail closed"
    );
    assert!(
        !sock_path.exists(),
        "halted restart must not leave a control socket capable of granting a lease"
    );
    assert!(
        restart_log.lock().unwrap().contains("NONCE_AHEAD_OF_CHAIN"),
        "restart must halt on R2: {}",
        restart_log.lock().unwrap()
    );
    assert!(
        restart_log.lock().unwrap().contains(&expected_order_id),
        "restart must reconcile the durable intent: {}",
        restart_log.lock().unwrap()
    );
    assert_seq_count_unchanged(&seq_count_first, 0, 0, Duration::from_millis(500));
}

#[test]
fn test_kill9_recovery_after_send_before_outcome() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let state_dir = tmp.path().join("state");
    std::fs::create_dir_all(&state_dir).expect("create state dir");
    std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    let sock_path = tmp.path().join("run").join("ctl.sock");
    std::fs::create_dir_all(sock_path.parent().unwrap()).unwrap();
    std::fs::set_permissions(sock_path.parent().unwrap(), std::fs::Permissions::from_mode(0o700)).unwrap();

    let (synth_path, expected_order_id, expected_nonce) =
        prepare_test_order(tmp.path(), 80507010, 0);

    let seq_count_first = tmp.path().join("seq_count_first.txt");

    let rpc_port = pick_unused_loopback_port();
    let mock_rpc_addr = format!("127.0.0.1:{}", rpc_port);

    // 1. Spawn harness with long synthetic outcome delay (10000ms = 10s)
    let bin = get_harness_bin();
    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock_path)
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synth_path)
        .arg("--mock-rpc-addr")
        .arg(&mock_rpc_addr)
        .arg("--test-seq-count-file")
        .arg(&seq_count_first)
        .arg("--exit-after-orders")
        .env("RH_TEST_PAUSE_AFTER_SEND_RAW", "1")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn harness");

    let child_pid = child.id() as i32;

    // Detect the post-send_raw pause hook on child stderr.
    let stderr = child.stderr.take().expect("child stderr");
    let sent_flag = Arc::new(Mutex::new(false));
    let sent_flag_clone = sent_flag.clone();
    std::thread::spawn(move || {
        let reader = BufReader::new(stderr);
        for l in reader.lines().map_while(Result::ok) {
            if l.contains("RH_TEST: SENT_AFTER_SEND_RAW") {
                *sent_flag_clone.lock().unwrap() = true;
                break;
            }
        }
    });

    let t_wait = Instant::now();
    while !sock_path.exists() {
        if t_wait.elapsed() > Duration::from_secs(60) {
            panic!("harness socket not created");
        }
        std::thread::sleep(Duration::from_millis(20));
    }

    let mut stream = UnixStream::connect(&sock_path).expect("connect to UDS");
    let mut reader = BufReader::new(stream.try_clone().unwrap());

    // Read hello
    let hello_line = read_line(&mut reader, Duration::from_secs(5));
    let hello_json: Value = serde_json::from_str(&hello_line).unwrap();
    assert_eq!(hello_json["type"], "hello");

    // Grant lease
    let lease_id = "kill9-test-lease-b";
    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1700000000000u64,
            "lease_id": lease_id,
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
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

    // Send heartbeat to trigger execution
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

    // Wait for order_sent (journal commit) and then for the post-send_raw pause marker.
    let tx_hash;
    loop {
        let line = read_line(&mut reader, Duration::from_secs(5));
        let v: Value = serde_json::from_str(&line).expect("parse line");
        if v["type"] == "order_sent" {
            assert_eq!(v["order_id"], expected_order_id);
            tx_hash = v["tx_hash"].as_str().expect("tx_hash string").to_string();
            break;
        }
    }
    let t_pause = Instant::now();
    while !*sent_flag.lock().unwrap() {
        if t_pause.elapsed() > Duration::from_secs(5) {
            panic!("harness did not reach the post-send_raw pause point in time");
        }
        std::thread::sleep(Duration::from_millis(20));
    }

    // Point (b): send_raw RETURNED -> the mock sequencer must have counted >=1 request and >0 bytes.
    let (reqs_before, bytes_before) =
        wait_seq_count(&seq_count_first, "sequencer received the sent order", |r, b| r >= 1 && b > 0);
    assert_eq!(reqs_before, 1, "exactly one request reached the sequencer before kill");
    assert!(bytes_before > 0);

    // 2. KILL -9 immediately! Outcome is pending in the 10s delay on the aux thread and NOT written to disk!
    unsafe {
        libc::kill(child_pid, libc::SIGKILL);
    }
    let _ = child.wait();

    // Remove old stale socket file
    let _ = std::fs::remove_file(&sock_path);

    // The tx reached the sequencer. On restart the mock RPC exposes latest=pending=1 and a receipt,
    // proving nonce 0 was consumed; no new synthetic order is queued.
    let mock_rpc = MockReadRpcServer::start(
        format!("127.0.0.1:{}", rpc_port).parse().unwrap(),
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        TEST_SIGNER_ADDRESS.to_string(),
        80507010,
        0,
    )
    .expect("start restart RPC");
    mock_rpc.set_nonces(1, 1);
    mock_rpc.register_receipt(MockReceiptRecord::new_success(&tx_hash, 80507010));

    let mut restart_child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock_path)
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--read-rpc-url")
        .arg(mock_rpc.url())
        .arg("--test-seq-count-file")
        .arg(&seq_count_first)
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .expect("restart harness");

    let restart_pid = restart_child.id() as i32;

    let t_wait2 = Instant::now();
    while !sock_path.exists() {
        if t_wait2.elapsed() > Duration::from_secs(60) {
            panic!("restarted harness socket not created");
        }
        std::thread::sleep(Duration::from_millis(20));
    }

    let r_stream = connect_uds_retry(&sock_path);
    let mut r_reader = BufReader::new(r_stream.try_clone().unwrap());

    // 4. Assert hello reports the reconciled open order and its confirmed receipt classification.
    let r_hello_line = read_line(&mut r_reader, Duration::from_secs(5));
    let r_hello: Value = serde_json::from_str(&r_hello_line).unwrap();
    assert_eq!(r_hello["type"], "hello");

    let open_orders = r_hello["open_orders"]
        .as_array()
        .expect("open_orders array");
    assert_eq!(
        open_orders.len(),
        1,
        "ANTI-FABRICATION: Restarted harness must recover exactly 1 open order, got {}",
        open_orders.len()
    );

    let recovered = &open_orders[0];
    assert_eq!(recovered["order_id"], expected_order_id);
    assert_eq!(recovered["nonce"], expected_nonce);
    assert_eq!(recovered["tx_hash"], tx_hash);
    assert_eq!(recovered["classification"], "mined-success");

    let mut r_stream = r_stream;
    let restart_lease = "kill9-test-restart-lease";
    send_json(
        &mut r_stream,
        &json!({
            "type": "grant_lease", "seq": 1, "ts_ms": 1700000000000u64,
            "lease_id": restart_lease, "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128, "ttl_s": 60,
            "nonce_expected": 1
        }),
    );
    let granted_ack = read_matching_lease_ack(&mut r_reader, Some(restart_lease));
    assert_eq!(
        granted_ack["lease_id"], restart_lease,
        "resend would be lease-eligible"
    );
    send_json(
        &mut r_stream,
        &json!({
            "type": "heartbeat", "seq": 2, "ts_ms": 1700000000100u64,
            "governor_ok": true, "daily_remaining_wei": 1_000_000_000_000_000_000u128,
            "lease_id": restart_lease, "lease_ttl_refreshed": true
        }),
    );

    // 5. With a real active lease and chain nonce evidence, the recovered order is not resent.
    let no_resend = catch_unwind(AssertUnwindSafe(|| {
        assert_seq_count_unchanged(
            &seq_count_first,
            reqs_before,
            bytes_before,
            Duration::from_millis(500),
        );
    }));

    // Always reap this test-owned child, including when a resend mutation breaks the assertion.
    unsafe {
        libc::kill(restart_pid, libc::SIGTERM);
    }
    let _ = restart_child.wait();
    if let Err(payload) = no_resend {
        resume_unwind(payload);
    }
}
