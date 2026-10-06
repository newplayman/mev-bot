mod common;

use common::{create_test_mock_sender, create_test_signer, get_golden_path, TestEnvSystem};
use rh_ctl::server::{ControlPlaneServer, ServerConfig};
use rh_ctl::types::{OutcomeResult, TokenDelta};
use rh_ctl::Clock;
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::Mode as SenderMode;
use rh_submit::{SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::Command;
use std::sync::Arc;
use std::time::Duration;

fn load_first_golden_input() -> SubmitInput {
    let golden_path = get_golden_path();
    let file = File::open(&golden_path).expect("open golden file");
    let reader = BufReader::new(file);

    for line_res in reader.lines() {
        let line = line_res.expect("read line");
        if line.trim().is_empty() {
            continue;
        }
        let record: Value = serde_json::from_str(&line).expect("parse json");
        if record.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            return SubmitInput::from_json(&common::golden_inputs(&record["inputs"])).expect("parse SubmitInput");
        }
    }
    panic!("no golden ok case found");
}

#[test]
fn test_fake_python_ctl_client_over_real_uds() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let mut input = load_first_golden_input();
    // Align now_unix with current system time for SystemClock test (M2 wall clock drift <= 2.0s)
    let current_now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .expect("time since epoch")
        .as_secs_f64();
    input.now_unix = current_now;

    // Start gate unleased with real SystemClock and initial nonce equal to input nonce
    let test_env = TestEnvSystem::new_unleased(input.nonce);
    test_env.block_clock.set_head_block(input.l2_head_block);

    // 1. Start ControlPlaneServer on the real UDS socket path
    let server_config = ServerConfig {
        socket_path: test_env.sock_path.clone(),
        instance_id: "rh-hotpath-submit-py".to_string(),
        version: "0.3".to_string(),
        mode: "live".to_string(),
        address: "0x1234567890abcdef1234567890abcdef12345678".to_string(),
        executor: common::EXECUTOR_ADDRESS.to_string(),
        armed: true,
        trace_path: None,
    };

    let _server = ControlPlaneServer::start(server_config, test_env.gate.clone(), test_env.clock.clone())
        .expect("start ControlPlaneServer");

    // Wait a brief moment for socket to bind
    std::thread::sleep(Duration::from_millis(50));

    // 2. Launch the fake Python client subprocess
    let script_path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("tests/fake_ctl_client.py");

    let mut py_child = Command::new("python3")
        .arg(&script_path)
        .arg(&test_env.sock_path)
        .arg("--allow-interleaved-lease-ack")
        .spawn()
        .expect("spawn fake_ctl_client.py");

    // Wait until Python client connects, receives hello, and sends grant_lease + heartbeat
    let mut ready = false;
    for _ in 0..100 {
        if test_env.gate.current_lease_id() == "py-test-lease-01" && test_env.gate.is_governor_ok() {
            ready = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    assert!(
        ready,
        "Python client did not complete grant_lease and heartbeat handshake in time"
    );

    // Pre-register tx with mock server
    let expected_raw_bytes = hex::decode(input.order_id().as_bytes()).unwrap_or_else(|_| vec![1, 2, 3]);
    mock_server.register_tx(&expected_raw_bytes, "0x150dcc2739a589f20f9b66848fb598d4081cce77566c5be152a7a9c8dd9c2050");

    // 3. Submitter executes order
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    // Re-sync now_unix with current gate clock right before submit (since Python handshake took >1s)
    input.now_unix = (test_env.gate.wall_now_ms() as f64) / 1000.0;

    let outcome = submitter
        .submit_order(&input)
        .expect("submit_order should succeed after python grant_lease & heartbeat");

    println!("Submitted order: order_id={}, tx_hash={}", outcome.order_id, outcome.tx_hash);

    // Give reader thread / mock server time to digest
    std::thread::sleep(Duration::from_millis(50));

    // 4. Report receipt outcome, which emits order_outcome to UDS and sets outcome_ack_pending
    submitter
        .report_outcome(
            &outcome.order_id,
            OutcomeResult::Success,
            1500,
            Some(input.l2_head_block),
            Some(1),
            vec![TokenDelta::new(
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                common::EXECUTOR_ADDRESS,
                "100",
            )],
        )
        .expect("report outcome");

    // 5. Wait for UDS reader thread to process outcome_ack into gate
    let mut ack_processed = false;
    for _ in 0..50 {
        if !test_env.gate.is_outcome_ack_pending() {
            ack_processed = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    assert!(ack_processed, "outcome_ack was not processed in time");

    // 6. Verify gate has cleared outcome_ack_pending: next order MUST be allowed
    let mut next_input = input.clone();
    next_input.nonce += 1;
    next_input.order["order_id"] = serde_json::json!("ord_after_py_ack");
    next_input.now_unix = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .expect("time since epoch")
        .as_secs_f64();
    test_env.gate.set_local_nonce_for_test(next_input.nonce);
    test_env.gate.set_nonce_snapshot(std::sync::Arc::new(
        rh_ctl::nonce::AtomicNonceSnapshot::new(
            next_input.nonce,
            0,
            test_env.clock.monotonic_now_ns(),
        ),
    ));

    let next_check_order = rh_ctl::gate::CheckOrder {
        order_id: next_input.order_id(),
        quote_block: next_input.quote_block(),
        head_block: next_input.l2_head_block,
        now_unix: next_input.now_unix,
        nonce: next_input.nonce,
        worst_case_wei: next_input.worst_case_wei(),
    };
    let next_permit = test_env.gate.check_and_reserve(&next_check_order);
    assert!(
        next_permit.is_ok(),
        "after python client sent outcome_ack, next order must be accepted! got {:?}",
        next_permit.err()
    );

    // 7. Wait for Python client process to cleanly exit
    let status = py_child.wait().expect("python client wait");
    assert!(
        status.success(),
        "fake_ctl_client.py failed with exit code: {:?}",
        status.code()
    );

    println!("VERIFIED: Python ctl client full handshake over real UDS passed with exit code 0");
}
