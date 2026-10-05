mod common;

use common::{create_test_mock_sender, create_test_signer, get_golden_path, TestEnv};
use rh_ctl::error::RefusalReason;
use rh_ctl::types::OutcomeResult;
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::Mode as SenderMode;
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::sync::Arc;

fn load_one_golden_input() -> SubmitInput {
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
            return SubmitInput::from_json(&record["inputs"]).expect("parse SubmitInput");
        }
    }
    panic!("no golden ok case found");
}

#[test]
fn test_fail_closed_lease_expiry() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let input = load_one_golden_input();
    test_env.gate.set_local_nonce_for_test(input.nonce);

    // Advance clock past lease TTL (3600 seconds)
    test_env.clock.advance_ms(3_601_000);

    // Keep heartbeat fresh without refreshing lease TTL, isolating LeaseExpired check
    test_env.gate.process_heartbeat(&rh_ctl::types::Heartbeat {
        seq: 10,
        ts_ms: test_env.gate.wall_now_ms(),
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000_000_000_000_000,
        lease_id: "lease-test-submit".to_string(),
        lease_ttl_refreshed: false,
    });

    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::GateRefused(refusal)) => {
            assert_eq!(
                refusal.reason,
                RefusalReason::LeaseExpired,
                "Expected LeaseExpired refusal"
            );
        }
        other => panic!("Expected GateRefused(LeaseExpired), got {:?}", other),
    }

    assert_eq!(mock_server.request_count(), 0, "no bytes written to socket on lease expiry");
}

#[test]
fn test_fail_closed_no_heartbeat() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let input = load_one_golden_input();
    test_env.gate.set_local_nonce_for_test(input.nonce);

    // Advance clock by 3.5 seconds without sending heartbeat (heartbeat threshold is 3.0s)
    test_env.clock.advance_ms(3_500);

    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::GateRefused(refusal)) => {
            assert_eq!(
                refusal.reason,
                RefusalReason::HeartbeatTimeout,
                "Expected HeartbeatTimeout refusal"
            );
        }
        other => panic!("Expected GateRefused(HeartbeatTimeout), got {:?}", other),
    }

    assert_eq!(mock_server.request_count(), 0, "no bytes written to socket on heartbeat timeout");
}

#[test]
fn test_fail_closed_missing_outcome_ack() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let input = load_one_golden_input();
    test_env.gate.set_local_nonce_for_test(input.nonce);

    // Send first order in Refuse mode to commit it
    let mut refuse_submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        Arc::new(create_test_signer()),
        create_test_mock_sender(&mock_server, SenderMode::Refuse).0,
        None,
        false,
        SubmitMode::Refuse,
    );

    let outcome = refuse_submitter.submit_order(&input).expect("first order");

    // Report outcome, placing gate in outcome_ack_pending = true state
    refuse_submitter
        .report_outcome(
            &outcome.order_id,
            OutcomeResult::Success,
            100,
            Some(input.l2_head_block),
            Some(1),
            serde_json::json!({}),
        )
        .expect("report outcome");

    // Attempt second order BEFORE outcome_ack
    let mut second_input = input.clone();
    second_input.nonce += 1;
    second_input.order["order_id"] = serde_json::json!("ord_second_no_ack");

    let res = submitter.submit_order(&second_input);
    match res {
        Err(SubmitError::GateRefused(refusal)) => {
            assert_eq!(
                refusal.reason,
                RefusalReason::PreviousOutcomeAckPending,
                "Expected PreviousOutcomeAckPending refusal"
            );
        }
        other => panic!("Expected GateRefused(PreviousOutcomeAckPending), got {:?}", other),
    }

    assert_eq!(mock_server.request_count(), 0, "no bytes written when outcome ack is pending");
}

#[test]
fn test_fail_closed_kill_file_present() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let input = load_one_golden_input();
    test_env.gate.set_local_nonce_for_test(input.nonce);

    // Create LIVE_STOP kill file
    std::fs::File::create(&test_env.kill_file).expect("create kill file");

    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::GateRefused(refusal)) => {
            assert_eq!(
                refusal.reason,
                RefusalReason::KillFilePresent,
                "Expected KillFilePresent refusal"
            );
        }
        other => panic!("Expected GateRefused(KillFilePresent), got {:?}", other),
    }

    assert_eq!(mock_server.request_count(), 0, "no bytes written when kill file is present");
}

#[test]
fn test_fail_closed_stale_quote_block() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let mut input = load_one_golden_input();
    test_env.gate.set_local_nonce_for_test(input.nonce);

    // Keep head block realistic, set quote_block lag to 20 blocks (> max_lag 10)
    let stale_quote = input.l2_head_block.saturating_sub(20);
    input.order["quote_block"] = serde_json::json!(stale_quote);

    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::GateRefused(refusal)) => {
            assert_eq!(
                refusal.reason,
                RefusalReason::StaleQuoteBlock,
                "Expected StaleQuoteBlock refusal"
            );
        }
        other => panic!("Expected GateRefused(StaleQuoteBlock), got {:?}", other),
    }

    assert_eq!(mock_server.request_count(), 0, "no bytes written when quote block is stale");
}

#[test]
fn test_fail_closed_nonce_mismatch() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let mut input = load_one_golden_input();
    // Gate nonce is 0, but order nonce is input.nonce + 999
    test_env.gate.set_local_nonce_for_test(50);
    input.nonce = 999;

    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::GateRefused(refusal)) => {
            assert_eq!(
                refusal.reason,
                RefusalReason::NonceMismatch,
                "Expected NonceMismatch refusal"
            );
        }
        other => panic!("Expected GateRefused(NonceMismatch), got {:?}", other),
    }

    assert_eq!(mock_server.request_count(), 0, "no bytes written when nonce mismatches");
}
