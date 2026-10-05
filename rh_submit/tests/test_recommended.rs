mod common;

use common::{create_test_mock_sender, create_test_signer, get_golden_path, TestEnv};
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::Mode as SenderMode;
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::sync::Arc;

fn load_one_golden_record() -> (SubmitInput, String, String) {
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
            let input = SubmitInput::from_json(&record["inputs"]).expect("parse SubmitInput");
            let raw_tx_hex = record["raw_tx_hex"].as_str().expect("raw_tx_hex").to_string();
            let tx_hash = record["tx_hash"].as_str().expect("tx_hash").to_string();
            return (input, raw_tx_hex, tx_hash);
        }
    }
    panic!("no golden ok case found");
}

#[test]
fn test_recommended_send_raw_failure_reports_not_included_and_halts() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let (input, _raw_hex, _tx_hash) = load_one_golden_record();
    test_env.align_with_input(&input);

    // Pause maintenance and break all connections to trigger write failure
    submitter.sender_mut().pause_maintenance_for_test();
    submitter.sender_mut().mark_all_connections_broken_for_test();

    let res = submitter.submit_order(&input);
    assert!(res.is_err(), "expected send failure");
    match res {
        Err(SubmitError::SendError(_)) => {}
        other => panic!("expected SendError, got {:?}", other),
    }

    // Recommended invariant: Gate must be latched halted immediately to prevent nonce reuse
    assert!(test_env.gate.is_halted(), "gate must be halted after send_raw failure");
    assert!(submitter.is_halted(), "submitter must report is_halted=true");

    // Any subsequent order must be rejected with Halted
    let res_next = submitter.submit_order(&input);
    match res_next {
        Err(SubmitError::Halted(_)) => {}
        other => panic!("expected SubmitError::Halted, got {:?}", other),
    }
}

#[test]
fn test_recommended_keccak_raw_tx_hash_verification() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let (input, expected_raw_hex, expected_tx_hash) = load_one_golden_record();
    test_env.align_with_input(&input);

    let expected_raw_bytes = hex::decode(expected_raw_hex.trim_start_matches("0x")).unwrap();
    mock_server.register_tx(&expected_raw_bytes, &expected_tx_hash);

    let outcome = submitter.submit_order(&input).expect("submit must succeed");

    // Recommended: Submitter verifies keccak(raw) == tx_hash before writing
    use tiny_keccak::{Hasher, Keccak};
    let mut hasher = Keccak::v256();
    let mut hash_bytes = [0u8; 32];
    hasher.update(&outcome.raw_tx_bytes);
    hasher.finalize(&mut hash_bytes);
    let recomputed = format!("0x{}", hex::encode(hash_bytes));

    assert_eq!(outcome.tx_hash, recomputed, "keccak(raw) must strictly match tx_hash");
    assert_eq!(outcome.tx_hash.to_lowercase(), expected_tx_hash.to_lowercase());
}
