//! Integration tests for rh-ctl-harness in mock-live mode (P3-C2b).
//!
//! SAFETY & PROTOCOL VALIDATIONS:
//! 1. Harness CLI rejects non-loopback --mock-rpc-addr at startup with non-zero exit code.
//! 2. Harness source scan asserts absence of real sequencer host and Sender::new constructor.
//! 3. Full end-to-end pipeline over real UDS:
//!    hello (v0.3, mock-live) -> grant_lease -> lease_ack -> heartbeat (governor_ok) ->
//!    order_sent -> receipt query null before outcome delay -> order_outcome (matching tx_hash) ->
//!    receipt query populated with consistent logs & status -> outcome_ack -> clean exit.

mod common;

use common::{get_golden_path, golden_record_line};
use serde_json::{json, Value};
use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Arc;
use std::time::{Duration, Instant};

fn get_harness_bin() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_rh-ctl-harness"))
}

static PORT_COUNTER: std::sync::atomic::AtomicU16 = std::sync::atomic::AtomicU16::new(0);

fn pick_unused_loopback_port() -> u16 {
    let offset = PORT_COUNTER.fetch_add(7, std::sync::atomic::Ordering::Relaxed) % 5000;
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

fn connect_uds_retry(sock_path: &Path, timeout: Duration) -> UnixStream {
    let deadline = Instant::now() + timeout;
    loop {
        if sock_path.exists()
            && let Ok(stream) = UnixStream::connect(sock_path)
        {
            return stream;
        }
        if Instant::now() >= deadline {
            panic!("failed to connect to UDS at {:?} within {:?}", sock_path, timeout);
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}

fn rpc_call(rpc_port: u16, method: &str, params: Value) -> Value {
    let addr = format!("127.0.0.1:{}", rpc_port);
    let mut stream = TcpStream::connect(&addr).expect("connect to mock RPC");
    stream
        .set_read_timeout(Some(Duration::from_secs(3)))
        .expect("set read timeout");

    let req_body = json!({
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params
    })
    .to_string();

    let http_req = format!(
        "POST / HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
        req_body.len(),
        req_body
    );

    stream.write_all(http_req.as_bytes()).expect("send http req");
    stream.flush().expect("flush http req");

    let mut resp = String::new();
    stream.read_to_string(&mut resp).expect("read http resp");

    let body_start = resp.find("\r\n\r\n").expect("find http body") + 4;
    let json_resp: Value =
        serde_json::from_str(&resp[body_start..]).expect("parse json rpc resp");
    json_resp.get("result").cloned().unwrap_or(Value::Null)
}

#[test]
fn test_harness_cli_rejects_non_loopback_rpc_addr() {
    let bin = get_harness_bin();
    let tmp = tempfile::tempdir().expect("tempdir");
    let sock = tmp.path().join("ctl.sock");
    let state = tmp.path().join("state");

    let output = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock)
        .arg("--state-dir")
        .arg(&state)
        .arg("--mode")
        .arg("mock-live")
        .arg("--mock-rpc-addr")
        .arg("1.2.3.4:18547")
        .output()
        .expect("execute harness");

    assert!(
        !output.status.success(),
        "harness must exit non-zero when non-loopback --mock-rpc-addr is provided"
    );
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("security violation") && stderr.contains("loopback"),
        "stderr must explain rejection of non-loopback address, got: {}",
        stderr
    );
}

#[test]
fn test_harness_source_scan_no_real_sequencer_host() {
    let harness_src = Path::new(env!("CARGO_MANIFEST_DIR")).join("src/bin/rh_ctl_harness.rs");
    let content = std::fs::read_to_string(&harness_src).expect("read rh_ctl_harness.rs");

    // The real sequencer domain name must NEVER appear in the harness source
    let forbidden_domain = ["sequencer", "mainnet", "chain", "robinhood", "com"].join(".");
    assert!(
        !content.contains(&forbidden_domain),
        "CRITICAL: harness binary source must NOT contain real sequencer host '{}'",
        forbidden_domain
    );

    // Sender::new constructor connects to real network and must be absent
    assert!(
        !content.contains("Sender::new("),
        "CRITICAL: harness must not call Sender::new real sequencer constructor"
    );
}

#[test]
fn test_harness_mock_live_full_pipeline() {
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
    let golden_line = golden_record_line(&golden_line.expect("found golden ok case"));

    let tmp_root = tempfile::tempdir().expect("tempdir");
    let sock_dir = tmp_root.path().join("run");
    std::fs::create_dir_all(&sock_dir).expect("create sock dir");
    std::fs::set_permissions(&sock_dir, std::fs::Permissions::from_mode(0o700))
        .expect("chmod 0700");
    let sock_path = sock_dir.join("ctl.sock");

    let state_dir = tmp_root.path().join("state");
    let synthetic_orders_path = tmp_root.path().join("synthetic_orders.jsonl");
    std::fs::write(&synthetic_orders_path, format!("{}\n", golden_line))
        .expect("write synthetic order");

    let rpc_port = pick_unused_loopback_port();
    let mock_rpc_addr = format!("127.0.0.1:{}", rpc_port);

    let bin = get_harness_bin();
    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock_path)
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synthetic_orders_path)
        .arg("--mock-rpc-addr")
        .arg(&mock_rpc_addr)
        .arg("--synthetic-outcome-delay-ms")
        .arg("150")
        .arg("--exit-after-orders")
        .stderr(std::process::Stdio::inherit())
        .spawn()
        .expect("spawn harness in mock-live");

    // Connect fake Python client over real UDS
    let mut stream = connect_uds_retry(&sock_path, Duration::from_secs(10));
    let mut reader = BufReader::new(stream.try_clone().expect("clone unixstream"));

    // 1. Receive hello (v0.3, mock-live)
    let hello_line = read_line(&mut reader, Duration::from_secs(5));
    let hello_json: Value = serde_json::from_str(&hello_line).expect("parse hello");
    assert_eq!(hello_json["type"], "hello");
    assert_eq!(hello_json["version"], "0.3");
    assert_eq!(hello_json["mode"], "mock-live");
    assert_eq!(
        hello_json["executor"],
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D"
    );
    let local_nonce = hello_json["local_nonce"].as_u64().unwrap_or(0);

    // 2. Grant lease
    let lease_id = "test-mock-live-lease-01";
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
            "nonce_expected": local_nonce
        }),
    );

    // 3. Receive lease_ack (absorb any idle unleased lease_ack if present)
    loop {
        let ack_line = read_line(&mut reader, Duration::from_secs(5));
        let ack_json: Value = serde_json::from_str(&ack_line).expect("parse lease_ack");
        if ack_json["type"] == "lease_ack"
            && ack_json.get("lease_id").and_then(|v| v.as_str()) == Some(lease_id)
        {
            assert_eq!(ack_json["lease_id"], lease_id);
            break;
        }
    }

    // 4. Send heartbeat with governor_ok=true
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

    // 5. Receive order_sent
    let sent_json = read_msg_of_type(&mut reader, "order_sent", Duration::from_secs(5));
    let tx_hash = sent_json["tx_hash"].as_str().expect("tx_hash string").to_string();
    let order_id = sent_json["order_id"].as_str().expect("order_id string").to_string();
    assert!(tx_hash.starts_with("0x") && tx_hash.len() == 66);
    assert_eq!(sent_json["nonce"], local_nonce);

    // 6. Test Mock RPC calls during in-flight:
    // (a) eth_chainId should return 0x1237
    let chain_id = rpc_call(rpc_port, "eth_chainId", json!([]));
    assert_eq!(chain_id, "0x1237");

    // (b) net_version should return 4663
    let net_ver = rpc_call(rpc_port, "net_version", json!([]));
    assert_eq!(net_ver, "4663");

    // (c) eth_getTransactionReceipt for in-flight tx should be NULL before outcome delay
    let early_rcpt = rpc_call(
        rpc_port,
        "eth_getTransactionReceipt",
        json!([tx_hash.clone()]),
    );
    assert!(
        early_rcpt.is_null(),
        "receipt must be null before outcome delay elapses"
    );

    // 7. Receive order_outcome
    let outcome_json = read_msg_of_type(&mut reader, "order_outcome", Duration::from_secs(5));
    assert_eq!(outcome_json["type"], "order_outcome");
    assert_eq!(outcome_json["order_id"], order_id);
    assert_eq!(outcome_json["tx_hash"], tx_hash);
    assert_eq!(outcome_json["result"], "success");

    let deltas = outcome_json["token_deltas"]
        .as_array()
        .expect("token_deltas array");
    assert_eq!(deltas.len(), 1);
    assert_eq!(
        deltas[0]["holder"],
        "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D"
    );
    assert_eq!(deltas[0]["amount"], "100");

    // 8. Now outcome delay has elapsed: eth_getTransactionReceipt must return populated receipt
    let final_rcpt = rpc_call(
        rpc_port,
        "eth_getTransactionReceipt",
        json!([tx_hash.clone()]),
    );
    assert!(
        !final_rcpt.is_null(),
        "receipt must be populated after outcome delay"
    );
    assert_eq!(
        final_rcpt["transactionHash"].as_str().unwrap().to_lowercase(),
        tx_hash.to_lowercase()
    );
    assert_eq!(final_rcpt["status"], "0x1");
    assert_eq!(
        final_rcpt["to"].as_str().unwrap().to_lowercase(),
        "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
    );

    let logs = final_rcpt["logs"].as_array().expect("logs array");
    assert!(
        logs.len() >= 2,
        "must have at least ArbExecuted and ERC20 Transfer logs"
    );
    assert_eq!(
        logs[0]["topics"][0],
        rh_submit::mock_rpc::ARB_EXECUTED_TOPIC0
    );
    assert_eq!(
        logs[1]["topics"][0],
        rh_submit::mock_rpc::ERC20_TRANSFER_TOPIC
    );

    // 9. Send outcome_ack
    send_json(
        &mut stream,
        &json!({
            "type": "outcome_ack",
            "seq": 3,
            "ts_ms": 1700000000300u64,
            "order_id": order_id,
            "governor_ok": true,
            "lease_remaining_orders": 4,
            "lease_remaining_wei": 999_900_000_000_000_000u128
        }),
    );

    // 10. Wait for child clean exit
    let exit_status = child.wait().expect("wait for harness child");
    assert!(
        exit_status.success(),
        "harness must exit 0 with --exit-after-orders, got: {:?}",
        exit_status
    );
}

#[test]
fn test_mock_live_raw_tx_matches_golden_re_stamped() {
    use common::{create_test_mock_sender, create_test_signer, TestEnv};
    use rh_sender::types::Mode as SenderMode;
    use rh_submit::{SubmitMode, Submitter};
    use tiny_keccak::{Hasher, Keccak};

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
    let golden_line = golden_record_line(&golden_line.expect("found golden ok case"));
    let rec: Value = serde_json::from_str(&golden_line).unwrap();
    let mut input = rh_submit::SubmitInput::from_json(&common::golden_inputs(&rec["inputs"])).unwrap();

    let mock_server = rh_sender::mock_server::MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);

    let cur_now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs_f64();
    let cur_head = 80507010u64;
    test_env.block_clock.set_head_block(cur_head);

    input.restamp(cur_now, cur_head, 0);
    test_env.align_with_input(&input);

    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::MockLive,
    );

    let outcome = submitter.submit_order(&input).expect("submit_order mock-live");
    assert!(!outcome.refused_by_mode);

    // 1. Verify keccak(raw_tx_bytes) == outcome.tx_hash
    let mut keccak = Keccak::v256();
    keccak.update(&outcome.raw_tx_bytes);
    let mut hash_bytes = [0u8; 32];
    keccak.finalize(&mut hash_bytes);
    let computed_hash = format!("0x{}", hex::encode(hash_bytes));
    assert_eq!(
        computed_hash.to_lowercase(),
        outcome.tx_hash.to_lowercase(),
        "computed keccak(raw) must equal signed tx_hash"
    );

    // 2. Verify bytes written to the loopback mock sequencer
    let mut received = false;
    for _ in 0..100 {
        if mock_server.request_count() >= 1 {
            received = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    assert!(received, "mock sequencer must receive sent raw transaction");

    let requests = mock_server.received_requests();
    assert!(!requests.is_empty(), "requests received");
    let req_bytes = &requests[0];
    let req_str = String::from_utf8_lossy(req_bytes);

    // Extract raw payload from JSON-RPC params
    let body_start = req_str.find("\r\n\r\n").expect("http body start") + 4;
    let body_json: Value = serde_json::from_str(&req_str[body_start..]).expect("parse json");
    let raw_hex = body_json["params"][0].as_str().expect("raw hex in params");
    let received_raw_bytes = hex::decode(raw_hex.trim_start_matches("0x")).expect("decode hex");

    assert_eq!(
        received_raw_bytes, outcome.raw_tx_bytes,
        "bytes transmitted to mock sequencer must equal submitter raw_tx_bytes"
    );

    // 3. Verify decoded transaction structure: EIP-1559 format (0x02 prefix)
    assert_eq!(outcome.raw_tx_bytes[0], 0x02, "must be EIP-1559 transaction");
}

#[test]
fn test_harness_mock_live_consecutive_synthetic_orders_success() {
    let golden_path = get_golden_path();
    let golden_file = File::open(&golden_path).expect("open golden file");
    let reader = BufReader::new(golden_file);
    let mut golden_lines = Vec::new();
    for l in reader.lines() {
        let line = l.expect("line");
        if let Ok(rec) = serde_json::from_str::<Value>(&line)
            && rec.get("expected").and_then(|v| v.as_str()) == Some("ok")
        {
            golden_lines.push(golden_record_line(&line));
            if golden_lines.len() >= 3 {
                break;
            }
        }
    }
    assert!(
        golden_lines.len() >= 3,
        "must have at least 3 golden ok cases, got {}",
        golden_lines.len()
    );

    let tmp_root = tempfile::tempdir().expect("tempdir");
    let sock_dir = tmp_root.path().join("run");
    std::fs::create_dir_all(&sock_dir).expect("create sock dir");
    std::fs::set_permissions(&sock_dir, std::fs::Permissions::from_mode(0o700))
        .expect("chmod 0700");
    let sock_path = sock_dir.join("ctl.sock");

    let state_dir = tmp_root.path().join("state");
    let synthetic_orders_path = tmp_root.path().join("synthetic_orders.jsonl");
    let orders_content = golden_lines.join("\n") + "\n";
    std::fs::write(&synthetic_orders_path, orders_content).expect("write synthetic orders");

    let rpc_port = pick_unused_loopback_port();
    let mock_rpc_addr = format!("127.0.0.1:{}", rpc_port);

    let bin = get_harness_bin();
    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock_path)
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synthetic_orders_path)
        .arg("--mock-rpc-addr")
        .arg(&mock_rpc_addr)
        .arg("--synthetic-outcome-delay-ms")
        .arg("50")
        .arg("--exit-after-orders")
        .spawn()
        .expect("spawn harness in mock-live");

    // Connect fake Python client over real UDS
    let mut stream = connect_uds_retry(&sock_path, Duration::from_secs(10));
    let mut reader = BufReader::new(stream.try_clone().expect("clone unixstream"));

    // 1. Hello
    let hello_line = read_line(&mut reader, Duration::from_secs(5));
    let hello_json: Value = serde_json::from_str(&hello_line).expect("parse hello");
    assert_eq!(hello_json["type"], "hello");
    let local_nonce = hello_json["local_nonce"].as_u64().unwrap_or(0);

    // 2. Grant lease for all 3 orders
    let lease_id = "lease-consecutive-3";
    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": 1700000000000u64,
            "lease_id": lease_id,
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u128,
            "max_gas_wei_per_order": 1_000_000_000_000_000u128,
            "ttl_s": 120,
            "nonce_expected": local_nonce
        }),
    );

    loop {
        let ack_line = read_line(&mut reader, Duration::from_secs(5));
        let ack_json: Value = serde_json::from_str(&ack_line).expect("parse lease_ack");
        if ack_json["type"] == "lease_ack"
            && ack_json.get("lease_id").and_then(|v| v.as_str()) == Some(lease_id)
        {
            break;
        }
    }

    send_json(
        &mut stream,
        &json!({
            "type": "heartbeat",
            "seq": 2,
            "ts_ms": 1700000000100u64,
            "governor_ok": true,
            "daily_remaining_wei": 10_000_000_000_000_000_000u128,
            "lease_id": lease_id,
            "lease_ttl_refreshed": true
        }),
    );

    let mut seen_order_ids = Vec::new();
    let mut seen_nonces = Vec::new();

    for order_idx in 0..3 {
        // (a) Receive order_sent
        let sent_json = read_msg_of_type(&mut reader, "order_sent", Duration::from_secs(5));
        let order_id = sent_json["order_id"].as_str().unwrap().to_string();
        let tx_hash = sent_json["tx_hash"].as_str().unwrap().to_string();
        let nonce = sent_json["nonce"].as_u64().unwrap();

        assert_eq!(order_id, format!("syn_{}", order_idx));
        assert_eq!(nonce, local_nonce + order_idx as u64);
        seen_order_ids.push(order_id.clone());
        seen_nonces.push(nonce);

        // (b) Receive order_outcome
        let outcome_json = read_msg_of_type(&mut reader, "order_outcome", Duration::from_secs(5));
        assert_eq!(outcome_json["order_id"], order_id);
        assert_eq!(outcome_json["tx_hash"], tx_hash);
        assert_eq!(outcome_json["result"], "success");

        // (c) Send outcome_ack
        send_json(
            &mut stream,
            &json!({
                "type": "outcome_ack",
                "seq": 10 + order_idx as u64,
                "ts_ms": 1700000000200u64 + order_idx as u64 * 100,
                "order_id": order_id,
                "governor_ok": true,
                "lease_remaining_orders": 2 - order_idx,
                "lease_remaining_wei": 9_000_000_000_000_000_000u128
            }),
        );

        // (d) Send heartbeat updating lease for next order
        send_json(
            &mut stream,
            &json!({
                "type": "heartbeat",
                "seq": 20 + order_idx as u64,
                "ts_ms": 1700000000300u64 + order_idx as u64 * 100,
                "governor_ok": true,
                "daily_remaining_wei": 9_000_000_000_000_000_000u128,
                "lease_id": lease_id,
                "lease_ttl_refreshed": true
            }),
        );
    }

    assert_eq!(seen_order_ids, vec!["syn_0", "syn_1", "syn_2"]);
    assert_eq!(
        seen_nonces,
        vec![local_nonce, local_nonce + 1, local_nonce + 2]
    );

    let exit_status = child.wait().expect("wait for child exit");
    assert!(
        exit_status.success(),
        "harness child must exit cleanly with status 0, got: {:?}",
        exit_status
    );
}

#[test]
fn test_harness_mock_live_wrong_hash_override_trips_halt_and_propagates_to_client() {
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
    let golden_line = golden_record_line(&golden_line.expect("found golden ok case"));

    let tmp_root = tempfile::tempdir().expect("tempdir");
    let sock_dir = tmp_root.path().join("run");
    std::fs::create_dir_all(&sock_dir).expect("create sock dir");
    std::fs::set_permissions(&sock_dir, std::fs::Permissions::from_mode(0o700))
        .expect("chmod 0700");
    let sock_path = sock_dir.join("ctl.sock");

    let state_dir = tmp_root.path().join("state");
    let synthetic_orders_path = tmp_root.path().join("synthetic_orders.jsonl");
    std::fs::write(&synthetic_orders_path, format!("{}\n", golden_line))
        .expect("write synthetic order");

    let rpc_port = pick_unused_loopback_port();
    let mock_rpc_addr = format!("127.0.0.1:{}", rpc_port);

    let bin = get_harness_bin();
    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock_path)
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synthetic_orders_path)
        .arg("--mock-rpc-addr")
        .arg(&mock_rpc_addr)
        .arg("--mock-seq-wrong-hash")
        .arg("--exit-after-orders")
        .spawn()
        .expect("spawn harness in mock-live with wrong-hash override");

    // Connect fake Python client over real UDS
    let mut stream = connect_uds_retry(&sock_path, Duration::from_secs(10));
    let mut reader = BufReader::new(stream.try_clone().expect("clone unixstream"));

    let hello_line = read_line(&mut reader, Duration::from_secs(5));
    let hello_json: Value = serde_json::from_str(&hello_line).expect("parse hello");
    let local_nonce = hello_json["local_nonce"].as_u64().unwrap_or(0);

    let lease_id = "lease-wrong-hash-test";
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
            "nonce_expected": local_nonce
        }),
    );

    loop {
        let ack_line = read_line(&mut reader, Duration::from_secs(5));
        let ack_json: Value = serde_json::from_str(&ack_line).expect("parse lease_ack");
        if ack_json["type"] == "lease_ack"
            && ack_json.get("lease_id").and_then(|v| v.as_str()) == Some(lease_id)
        {
            break;
        }
    }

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

    // Read messages from UDS until halted message is received
    let mut halted_msg = None;
    let t_deadline = Instant::now() + Duration::from_secs(5);
    while Instant::now() < t_deadline {
        let line = read_line(&mut reader, Duration::from_secs(3));
        if let Ok(msg) = serde_json::from_str::<Value>(&line)
            && msg["type"] == "halted"
        {
            halted_msg = Some(msg);
            break;
        }
    }

    let halted_json = halted_msg.expect("fake Python client must receive 'halted' message");
    let reason = halted_json["reason"].as_str().expect("halted reason string");
    assert!(
        reason.starts_with("SENDER_HALTED:"),
        "halt reason must start with SENDER_HALTED:, got: {}",
        reason
    );
    assert!(
        reason.contains("classification") && reason.contains("garbage"),
        "halt reason must describe classification (garbage), got: {}",
        reason
    );

    // Harness process must exit non-zero
    let exit_status = child.wait().expect("wait for harness child");
    assert!(
        !exit_status.success(),
        "harness must exit non-zero on sender/gate halt, got: {:?}",
        exit_status
    );
}

#[test]
fn test_harness_aux_outcome_handoff_failure_halts() {
    let bin = get_harness_bin();
    let tmp = tempfile::tempdir().expect("tempdir");
    let sock_dir = tmp.path().join("run");
    std::fs::create_dir_all(&sock_dir).expect("create sock dir");
    std::fs::set_permissions(&sock_dir, std::fs::Permissions::from_mode(0o700))
        .expect("chmod 0700");
    let sock_path = sock_dir.join("ctl.sock");
    let state_dir = tmp.path().join("state");
    std::fs::create_dir_all(&state_dir).expect("create state dir");

    let golden_path = get_golden_path();
    let synthetic_orders_path = tmp.path().join("synthetic_orders.jsonl");
    let golden_file = File::open(&golden_path).expect("open golden file");
    let mut syn_file = File::create(&synthetic_orders_path).expect("create syn file");
    let mut reader = BufReader::new(golden_file);
    let mut first_line = String::new();
    reader.read_line(&mut first_line).expect("read first line");
    first_line = golden_record_line(&first_line);
    syn_file.write_all(first_line.as_bytes()).expect("write syn file");
    syn_file.flush().expect("flush syn file");

    let rpc_port = pick_unused_loopback_port();
    let mock_rpc_addr = format!("127.0.0.1:{}", rpc_port);

    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock_path)
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synthetic_orders_path)
        .arg("--mock-rpc-addr")
        .arg(&mock_rpc_addr)
        .arg("--test-drop-aux-worker")
        .arg("--exit-after-orders")
        .spawn()
        .expect("spawn harness with dropped aux worker");

    // Connect fake Python client over real UDS
    let mut stream = connect_uds_retry(&sock_path, Duration::from_secs(10));
    let mut reader = BufReader::new(stream.try_clone().expect("clone unixstream"));

    let hello_line = read_line(&mut reader, Duration::from_secs(5));
    let hello_json: Value = serde_json::from_str(&hello_line).expect("parse hello");
    let local_nonce = hello_json["local_nonce"].as_u64().unwrap_or(0);

    let lease_id = "lease-aux-drop-test";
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
            "nonce_expected": local_nonce
        }),
    );

    loop {
        let ack_line = read_line(&mut reader, Duration::from_secs(5));
        let ack_json: Value = serde_json::from_str(&ack_line).expect("parse lease_ack");
        if ack_json["type"] == "lease_ack"
            && ack_json.get("lease_id").and_then(|v| v.as_str()) == Some(lease_id)
        {
            break;
        }
    }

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

    // Read messages from UDS until halted message is received
    let mut halted_msg = None;
    let t_deadline = Instant::now() + Duration::from_secs(5);
    while Instant::now() < t_deadline {
        let line = read_line(&mut reader, Duration::from_secs(3));
        if let Ok(msg) = serde_json::from_str::<Value>(&line)
            && msg["type"] == "halted"
        {
            halted_msg = Some(msg);
            break;
        }
    }

    let halted_json = halted_msg.expect("client must receive 'halted' message");
    let reason = halted_json["reason"].as_str().expect("halted reason string");
    assert_eq!(
        reason, "AUX_OUTCOME_HANDOFF_FAILED",
        "halt reason must be AUX_OUTCOME_HANDOFF_FAILED, got: {}",
        reason
    );

    // Harness process must exit non-zero
    let exit_status = child.wait().expect("wait for harness child");
    assert!(
        !exit_status.success(),
        "harness must exit non-zero on aux handoff failure halt, got: {:?}",
        exit_status
    );
}

#[test]
fn test_m5_exit_after_orders_final_halt_check() {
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
    let golden_line = golden_record_line(&golden_line.expect("found golden ok case"));

    let tmp_root = tempfile::tempdir().expect("tempdir");
    let sock_dir = tmp_root.path().join("run");
    std::fs::create_dir_all(&sock_dir).expect("create sock dir");
    std::fs::set_permissions(&sock_dir, std::fs::Permissions::from_mode(0o700))
        .expect("chmod 0700");
    let sock_path = sock_dir.join("ctl.sock");

    let state_dir = tmp_root.path().join("state");
    let synthetic_orders_path = tmp_root.path().join("synthetic_orders.jsonl");
    std::fs::write(&synthetic_orders_path, format!("{}\n", golden_line))
        .expect("write synthetic order");

    let rpc_port = pick_unused_loopback_port();
    let mock_rpc_addr = format!("127.0.0.1:{}", rpc_port);

    let bin = get_harness_bin();
    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock_path)
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--mode")
        .arg("mock-live")
        .arg("--synthetic-orders")
        .arg(&synthetic_orders_path)
        .arg("--mock-rpc-addr")
        .arg(&mock_rpc_addr)
        .arg("--synthetic-outcome-delay-ms")
        .arg("100")
        .arg("--exit-after-orders")
        .spawn()
        .expect("spawn harness in mock-live for m5 test");

    let t_wait = Instant::now();
    while !sock_path.exists() {
        if t_wait.elapsed() > Duration::from_secs(5) {
            let _ = child.kill();
            panic!("harness did not create socket in time");
        }
        std::thread::sleep(Duration::from_millis(20));
    }

    let mut stream = UnixStream::connect(&sock_path).expect("connect to UDS");
    let mut reader = BufReader::new(stream.try_clone().expect("clone unixstream"));

    let hello_line = read_line(&mut reader, Duration::from_secs(5));
    let hello_json: Value = serde_json::from_str(&hello_line).expect("parse hello");
    let local_nonce = hello_json["local_nonce"].as_u64().unwrap_or(0);

    let lease_id = "test-m5-lease";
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
            "nonce_expected": local_nonce
        }),
    );

    loop {
        let ack_line = read_line(&mut reader, Duration::from_secs(5));
        let ack_json: Value = serde_json::from_str(&ack_line).expect("parse lease_ack");
        if ack_json["type"] == "lease_ack"
            && ack_json.get("lease_id").and_then(|v| v.as_str()) == Some(lease_id)
        {
            break;
        }
    }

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

    let order_id;
    loop {
        let line = read_line(&mut reader, Duration::from_secs(5));
        let json_msg: Value = serde_json::from_str(&line).expect("parse order_sent");
        if json_msg["type"] == "order_sent" {
            order_id = json_msg["order_id"].as_str().unwrap().to_string();
            break;
        }
    }

    // Send outcome_ack immediately followed by an invalid grant_lease with mismatched nonce to trip gate halt
    send_json(
        &mut stream,
        &json!({
            "type": "outcome_ack",
            "seq": 3,
            "ts_ms": 1700000000300u64,
            "order_id": order_id,
            "governor_ok": true,
            "lease_remaining_orders": 2,
            "lease_remaining_wei": 9_900_000_000_000_000u128
        }),
    );

    send_json(
        &mut stream,
        &json!({
            "type": "grant_lease",
            "seq": 4,
            "ts_ms": 1700000000400u64,
            "lease_id": "bad-nonce-lease",
            "max_orders": 1,
            "max_spend_wei": 10_000_000_000_000_000u128,
            "max_gas_wei_per_order": 100_000_000_000_000u128,
            "ttl_s": 60,
            "nonce_expected": 999_999u64 // Trips gate.halt!
        }),
    );

    // With m5 check in place, the harness detects gate.is_halted() right before exit_after_orders and exits with code 1
    let exit_status = child.wait().expect("wait for harness child");
    assert_eq!(
        exit_status.code(),
        Some(1),
        "Harness must fail-closed exit with code 1 if gate is halted before exit_after_orders (m5)"
    );
}
