//! M2 (v0.4 review): the I1 invariant "intent durable BEFORE send" must be guarded by tests.
//! Fault-injection hook (`PresendJournal::sync_fault_hook`, compiled only under cfg(test) /
//! feature test-helpers) makes the journal's fdatasync fail.

mod common;

use common::{create_test_mock_sender, create_test_signer, get_golden_path, TestEnv};
use rh_ctl::error::CtlError;
use rh_ctl::types::OutboundMessage;
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::Mode as SenderMode;
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::sync::atomic::Ordering;
use std::sync::Arc;

fn load_one_golden_record() -> (SubmitInput, Vec<u8>, String) {
    let file = File::open(get_golden_path()).expect("open golden file");
    for line in BufReader::new(file).lines() {
        let line = line.expect("read line");
        if line.trim().is_empty() {
            continue;
        }
        let record: Value = serde_json::from_str(&line).expect("parse json");
        if record.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            let input = SubmitInput::from_json(&common::golden_inputs(&record["inputs"])).expect("parse SubmitInput");
            let raw = hex::decode(record["raw_tx_hex"].as_str().expect("raw").trim_start_matches("0x"))
                .expect("hex");
            let hash = record["tx_hash"].as_str().expect("hash").to_string();
            return (input, raw, hash);
        }
    }
    panic!("no golden ok case found");
}

fn wait_requests(mock: &MockTlsServer, want: usize) -> usize {
    let t0 = std::time::Instant::now();
    while mock.request_count() < want && t0.elapsed() < std::time::Duration::from_secs(5) {
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    mock.request_count()
}

fn make_submitter(env: &TestEnv, mock: &MockTlsServer) -> Submitter {
    let (sender, keys) = create_test_mock_sender(mock, SenderMode::Live);
    Submitter::new_test_mock(
        env.gate.clone(),
        Arc::new(create_test_signer()),
        sender,
        env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    )
}

#[test]
fn test_m2_sync_failure_aborts_permit_sends_zero_bytes_and_halts() {
    let mock = MockTlsServer::start();
    let env = TestEnv::new(0);
    let mut submitter = make_submitter(&env, &mock);
    let (input, raw, hash) = load_one_golden_record();
    mock.register_tx(&raw, &hash);
    env.align_with_input(&input);

    let (tx, rx) = std::sync::mpsc::channel::<OutboundMessage>();
    env.gate.set_outbound_sender(tx);

    let lease_before = env.gate.create_idle_lease_ack();
    let nonce_before = env.gate.local_nonce();
    let seq_before = env.journal.current_seq();

    let hook = env.journal.sync_fault_hook();
    hook.fail_sync.store(true, Ordering::SeqCst);

    let res = submitter.submit_order(&input);
    match &res {
        Err(SubmitError::GateCommitError(CtlError::Io(_))) => {}
        other => panic!("expected GateCommitError(Io) on sync failure, got {:?}", other),
    }

    // ZERO bytes reached the mock sequencer (grace period: the mock counts asynchronously),
    // and the submitter never even built a request.
    std::thread::sleep(std::time::Duration::from_millis(300));
    assert!(submitter.last_built_request_bytes().is_empty(), "no request built after sync failure");
    assert_eq!(mock.request_count(), 0, "no request may reach the sequencer after sync failure");
    assert!(
        mock.received_requests().iter().all(|r| r.is_empty()),
        "no bytes may reach the sequencer after sync failure"
    );

    // fdatasync attempts: 1 for the intent + 1 for the abort record the submitter then tries
    // to write (that one fails too because the hook is still armed). Not skipped, not retried.
    assert_eq!(hook.sync_calls.load(Ordering::SeqCst), 2, "intent sync + abort-record sync");

    // No lease / nonce / journal side effects.
    let lease_after = env.gate.create_idle_lease_ack();
    assert_eq!(lease_after.orders_left, lease_before.orders_left, "lease orders unchanged");
    assert_eq!(lease_after.spend_left_wei, lease_before.spend_left_wei, "lease spend unchanged");
    assert_eq!(env.gate.local_nonce(), nonce_before, "nonce unchanged");
    assert_eq!(env.journal.current_seq(), seq_before, "journal seq not advanced");
    assert!(
        !env.gate.is_outcome_ack_pending(),
        "outcome-ack-pending must not be set for a never-sent order"
    );

    // Gate is latched halted with a journal reason; no order_sent was ever pushed.
    assert!(env.gate.is_halted(), "gate must halt on journal sync failure");
    let reason = env.gate.halt_reason().expect("halt reason");
    assert!(reason.starts_with("JOURNAL_WRITE_FAILED"), "halt reason: {}", reason);
    let msgs: Vec<OutboundMessage> = rx.try_iter().collect();
    assert!(
        !msgs.iter().any(|m| matches!(m, OutboundMessage::OrderSent(_))),
        "order_sent must not be emitted: {:?}",
        msgs
    );

    // The non-durable intent must not be recoverable as an open order.
    hook.fail_sync.store(false, Ordering::SeqCst);
    let open = env.journal.recover_open_orders().expect("recover");
    assert!(open.is_empty(), "failed intent must not be recovered as open: {:?}", open);

    // Permit is released (a halted gate refuses further orders; verify via submitter).
    let res2 = submitter.submit_order(&input);
    assert!(res2.is_err(), "halted gate must refuse the next order");
    assert_eq!(mock.request_count(), 0, "still zero bytes after the second attempt");
}

#[test]
fn test_m2_control_without_fault_syncs_once_and_sends_once() {
    let mock = MockTlsServer::start();
    let env = TestEnv::new(0);
    let mut submitter = make_submitter(&env, &mock);
    let (input, raw, hash) = load_one_golden_record();
    mock.register_tx(&raw, &hash);
    env.align_with_input(&input);
    // Same wiring as the failure test, only the hook is off: proves the failure test's
    // assertions are not vacuous (the order does go out and fdatasync is really issued).
    let hook = env.journal.sync_fault_hook();
    let res = submitter.submit_order(&input);
    assert!(res.is_ok(), "control order must succeed: {:?}", res);
    assert_eq!(hook.sync_calls.load(Ordering::SeqCst), 1, "exactly one intent fdatasync");
    assert_eq!(wait_requests(&mock, 1), 1, "exactly one request reaches the sequencer");
    assert!(!env.gate.is_halted());
    assert_eq!(env.journal.recover_open_orders().expect("recover").len(), 1);
}
