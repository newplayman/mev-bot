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
            let input = SubmitInput::from_json(&common::golden_inputs(&record["inputs"])).expect("parse SubmitInput");
            let raw_tx_hex = record["raw_tx_hex"].as_str().expect("raw_tx_hex").to_string();
            let tx_hash = record["tx_hash"].as_str().expect("tx_hash").to_string();
            return (input, raw_tx_hex, tx_hash);
        }
    }
    panic!("no golden ok case found");
}

fn load_one_golden_input() -> SubmitInput {
    load_one_golden_record().0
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
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let mut input = load_one_golden_input();
    test_env.align_with_input(&input);

    // Advance clock past lease TTL (3600 seconds)
    test_env.clock.advance_ms(3_601_000);
    input.now_unix += 3601.0;

    // Keep heartbeat fresh without refreshing lease TTL, isolating LeaseExpired check
    test_env.gate.process_heartbeat(&rh_ctl::types::Heartbeat {
        seq: 10,
        ts_ms: test_env.gate.wall_now_ms(),
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000_000_000_000_000,
        lease_id: Some("lease-test-submit".to_string()),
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
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let mut input = load_one_golden_input();
    test_env.align_with_input(&input);

    // Advance clock by 3.5 seconds without sending heartbeat (heartbeat threshold is 3.0s)
    test_env.clock.advance_ms(3_500);
    input.now_unix += 3.5;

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
        test_env.block_clock.clone(),
        Some(keys.clone()),
        true,
        SubmitMode::Live,
    );

    let (input, raw_tx_hex, tx_hash) = load_one_golden_record();
    test_env.align_with_input(&input);

    let expected_raw_bytes = hex::decode(raw_tx_hex.trim_start_matches("0x")).unwrap();
    mock_server.register_tx(&expected_raw_bytes, &tx_hash);

    // Send first order in Live mode to commit it
    let outcome = submitter.submit_order(&input).expect("first order");

    // Report outcome, placing gate in outcome_ack_pending = true state
    submitter
        .report_outcome(
            &outcome.order_id,
            OutcomeResult::Success,
            100,
            Some(input.l2_head_block),
            Some(1),
            Vec::new(),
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

    assert_eq!(mock_server.request_count(), 1, "only first order written when outcome ack is pending");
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
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let input = load_one_golden_input();
    test_env.align_with_input(&input);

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
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let mut input = load_one_golden_input();
    test_env.align_with_input(&input);

    // Keep head block realistic, set quote_block lag to 120 blocks (> max_quote_lag_blocks 100)
    let stale_quote = input.l2_head_block.saturating_sub(120);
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
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let mut input = load_one_golden_input();
    test_env.align_with_input(&input);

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

#[test]
fn test_m2_forged_now_unix_rejected() {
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

    let mut input = load_one_golden_input();
    test_env.align_with_input(&input);

    // Forge now_unix with drift > 2.0s
    input.now_unix += 5.0;

    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::GateRefused(refusal)) => {
            assert_eq!(refusal.reason, RefusalReason::WallTimeDrift);
        }
        other => panic!("Expected WallTimeDrift, got {:?}", other),
    }
}

#[test]
fn test_m2_forged_head_block_rejected() {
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

    let mut input = load_one_golden_input();
    test_env.align_with_input(&input);

    // Forge head_block not matching independent block_clock
    input.l2_head_block += 10;

    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::GateRefused(refusal)) => {
            assert_eq!(refusal.reason, RefusalReason::HeadBlockMismatch);
        }
        other => panic!("Expected HeadBlockMismatch, got {:?}", other),
    }
}

/// m4: Submitter-path halt: independent test verifying sender halt propagation to Gate and fail-closed latch
#[test]
fn test_m4_submitter_path_halt_propagation() {
    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    // Explicitly trip the sender halt latch
    sender.halted_latch().trip("simulated sender fatal error");
    assert!(sender.is_halted());

    let test_env = TestEnv::new(0);
    assert!(!test_env.gate.is_halted(), "Gate must initially not be halted");

    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        test_env.block_clock.clone(),
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let input = load_one_golden_input();
    test_env.align_with_input(&input);

    // Submitter must detect sender halt, latch gate.halt, and return Err(SubmitError::Halted)
    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::Halted(msg)) => {
            assert!(
                msg.contains("simulated sender fatal error"),
                "Expected halt message to contain sender error, got: {}",
                msg
            );
        }
        other => panic!("Expected SubmitError::Halted, got {:?}", other),
    }

    // Gate itself must now be latched into halted state
    assert!(test_env.gate.is_halted(), "Gate must be latched into halted state");

    // Any subsequent submission must also immediately fail closed with Halted
    let res2 = submitter.submit_order(&input);
    assert!(matches!(res2, Err(SubmitError::Halted(_))));
}

#[test]
fn test_m7_missing_sender_halts_gate() {
    let signer = Arc::new(create_test_signer());
    let test_env = TestEnv::new(0);
    let input = load_one_golden_input();
    test_env.align_with_input(&input);

    // Submitter configured with None sender in Live mode
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        None,
        test_env.block_clock.clone(),
        Some(rh_sender::LiveKeys::new_test_token()),
        true,
        SubmitMode::Live,
    );

    assert!(!test_env.gate.is_halted(), "Gate must not be halted initially");

    let res = submitter.submit_order(&input);
    match res {
        Err(SubmitError::Halted(msg)) => {
            assert!(
                msg.contains("missing sender in broadcast mode after commit_sent"),
                "Expected missing sender message, got: {}",
                msg
            );
        }
        other => panic!("Expected SubmitError::Halted, got {:?}", other),
    }

    // Gate must be halted by m7 check
    assert!(
        test_env.gate.is_halted(),
        "Gate must be halted when sender is missing after commit_sent (m7)"
    );
}
