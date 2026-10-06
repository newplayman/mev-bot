// v0.4 review minors that need the full submit chain (m3, m4 wiring, m8 end-to-end).
mod common;

use common::{create_test_mock_sender, create_test_signer, get_golden_path, TestEnv};
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::Mode as SenderMode;
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::sync::Arc;

fn load_golden() -> (SubmitInput, Vec<u8>, String) {
    let file = File::open(get_golden_path()).expect("open golden");
    for line in BufReader::new(file).lines() {
        let line = line.unwrap();
        if line.trim().is_empty() {
            continue;
        }
        let rec: Value = serde_json::from_str(&line).unwrap();
        if rec.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            let input = SubmitInput::from_json(&common::golden_inputs(&rec["inputs"])).unwrap();
            let raw = hex::decode(rec["raw_tx_hex"].as_str().unwrap().trim_start_matches("0x")).unwrap();
            return (input, raw, rec["tx_hash"].as_str().unwrap().to_string());
        }
    }
    panic!("no golden ok case");
}

#[test]
fn test_m8_intent_slot_carries_raw_tx_len_and_keccak_end_to_end() {
    let mock = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock, SenderMode::Live);
    let env = TestEnv::new(0);
    let mut sub = Submitter::new_test_mock(
        env.gate.clone(),
        Arc::new(create_test_signer()),
        sender,
        env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );
    let (input, raw, tx_hash) = load_golden();
    mock.register_tx(&raw, &tx_hash);
    env.align_with_input(&input);
    let out = sub.submit_order(&input).expect("submit");
    assert_eq!(out.raw_tx_bytes, raw, "signed raw must equal golden raw");

    let bytes = std::fs::read(&env.journal_path).unwrap();
    let slot = &bytes[0..512];
    assert_eq!(&slot[0..4], b"RHPJ");
    let len = u32::from_le_bytes(slot[344..348].try_into().unwrap()) as usize;
    assert_eq!(len, raw.len(), "journaled raw_tx_len vs signed raw len");
    let want = hex::decode(tx_hash.trim_start_matches("0x")).unwrap();
    assert_eq!(&slot[348..380], &want[..], "journaled raw_tx keccak vs golden tx_hash");
}

#[test]
fn test_m3_post_commit_failure_path_journals_not_included_and_halts() {
    // m3 (recorded behaviour): after commit_sent, a failure (here: no sender in broadcast mode)
    // runs the outcome journal write ON THE HOT THREAD and halts. Documented + pinned by this test.
    let env = TestEnv::new(0);
    let mut sub = Submitter::new_test_mock(
        env.gate.clone(),
        Arc::new(create_test_signer()),
        None,
        env.block_clock.clone(),
        None,
        true,
        SubmitMode::MockLive,
    );
    let (input, _raw, _hash) = load_golden();
    env.align_with_input(&input);
    let r = sub.submit_order(&input);
    assert!(matches!(r, Err(SubmitError::Halted(_))), "got {:?}", r);
    assert!(env.gate.is_halted(), "gate must halt after post-commit failure");
    // nonce is consumed (never reused) and the order is closed by a journaled not_included outcome
    assert_eq!(env.gate.local_nonce(), input.nonce + 1, "nonce must not be reused");
    assert!(
        env.journal.recover_open_orders().unwrap().is_empty(),
        "order must be completed (outcome journaled), not left open"
    );
}

#[test]
fn test_m4_harness_marks_its_submit_thread_hot_before_submitting() {
    let src = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/src/bin/rh_ctl_harness.rs")).unwrap();
    let hot = src.find("set_hot_path_thread(true)").expect("harness must call set_hot_path_thread(true)");
    let submit = src.find("submitter.submit_order(").expect("harness submit call");
    assert!(hot < submit, "set_hot_path_thread(true) (byte {}) must precede submit_order (byte {})", hot, submit);
}
