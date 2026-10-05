mod common;

use common::{create_test_mock_sender, create_test_signer, get_golden_path, TestEnv};
use rh_ctl::types::{OutcomeAck, OutcomeResult};
use rh_ctl::Clock;
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::Mode as SenderMode;
use rh_submit::{SubmitInput, SubmitMode, Submitter};
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::sync::Arc;
use std::time::Duration;

#[test]
fn test_golden_live_mode_against_mock_socket_matches_byte_exact() {
    let golden_path = get_golden_path();
    assert!(golden_path.exists(), "golden file not found: {:?}", golden_path);

    let file = File::open(&golden_path).expect("open golden file");
    let reader = BufReader::new(file);

    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Live);
    let signer = Arc::new(create_test_signer());

    // Wait for warmup TLS handshakes (2 connections)
    for _ in 0..50 {
        if mock_server.handshake_count() == 2 {
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    assert_eq!(mock_server.handshake_count(), 2, "warmup handshakes established");

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        Some(keys),
        true,
        SubmitMode::Live,
    );

    let mut ok_samples_checked = 0usize;
    let mut total_bytes_verified = 0usize;

    for (line_idx, line_res) in reader.lines().enumerate() {
        let line = line_res.expect("read line");
        let line_trimmed = line.trim();
        if line_trimmed.is_empty() {
            continue;
        }

        let record: Value = serde_json::from_str(line_trimmed).expect("parse json");
        if record.get("expected").and_then(|v| v.as_str()) != Some("ok") {
            continue;
        }

        let case_id = record["case_id"].as_str().unwrap_or("unknown");
        let inputs_val = &record["inputs"];
        let expected_raw_hex = record["raw_tx_hex"].as_str().expect("missing raw_tx_hex");
        let expected_tx_hash = record["tx_hash"].as_str().expect("missing tx_hash");

        let input = SubmitInput::from_json(inputs_val).expect("parse SubmitInput");

        // Align gate nonce for each golden case
        test_env.gate.set_local_nonce_for_test(input.nonce);

        // Pre-register tx with mock server to ensure successful RPC hash return
        let expected_raw_bytes = hex::decode(expected_raw_hex.trim_start_matches("0x")).unwrap();
        mock_server.register_tx(&expected_raw_bytes, expected_tx_hash);

        let initial_req_count = mock_server.request_count();

        // Run submit chain
        let outcome = submitter
            .submit_order(&input)
            .unwrap_or_else(|e| panic!("[{}] submit_order failed at line {}: {:?}", case_id, line_idx + 1, e));

        // 1. Verify byte-for-byte exact equality between output raw tx and golden raw_tx_hex
        assert_eq!(
            outcome.raw_tx_hex.to_lowercase(),
            expected_raw_hex.to_lowercase(),
            "[{}] byte mismatch: outcome raw_tx_hex != golden raw_tx_hex",
            case_id
        );
        assert_eq!(
            outcome.tx_hash.to_lowercase(),
            expected_tx_hash.to_lowercase(),
            "[{}] hash mismatch: outcome tx_hash != golden tx_hash",
            case_id
        );

        // 2. Verify bytes actually transmitted to mock TLS socket
        let mut received = false;
        for _ in 0..100 {
            if mock_server.request_count() == initial_req_count + 1 {
                received = true;
                break;
            }
            std::thread::sleep(Duration::from_millis(2));
        }
        assert!(
            received,
            "[{}] mock server did not receive exactly 1 request within timeout (got {})",
            case_id,
            mock_server.request_count() - initial_req_count
        );

        let received_all = mock_server.received_requests();
        let last_req = received_all.last().expect("must have last request");

        // Request string must contain the exact raw tx hex payload
        let req_str = String::from_utf8_lossy(last_req);
        let expected_clean_hex = expected_raw_hex.trim_start_matches("0x").to_lowercase();
        assert!(
            req_str.to_lowercase().contains(&expected_clean_hex),
            "[{}] mock socket payload missing exact golden hex bytes",
            case_id
        );

        total_bytes_verified += outcome.raw_tx_bytes.len();
        ok_samples_checked += 1;

        // 3. Clear in-flight and report outcome + ack to prepare gate for next order
        submitter
            .report_outcome(
                &outcome.order_id,
                OutcomeResult::Success,
                1000,
                Some(input.l2_head_block),
                Some(1),
                serde_json::json!({}),
            )
            .expect("report outcome");

        submitter
            .process_outcome_ack(&OutcomeAck {
                seq: test_env.gate.next_seq(),
                ts_ms: test_env.clock.wall_now_ms(),
                order_id: outcome.order_id.clone(),
                governor_ok: true,
                lease_remaining_orders: 100_000,
                lease_remaining_wei: 1_000_000_000_000_000_000_000,
            })
            .expect("process outcome ack");

        if ok_samples_checked >= 60 {
            // Evaluated >= 50 golden cases as required by spec
            break;
        }
    }

    assert!(
        ok_samples_checked >= 50,
        "ANTI-FABRICATION: checked {} golden cases, required >= 50",
        ok_samples_checked
    );
    println!(
        "VERIFIED: {} golden samples byte-for-byte exact against mock sequencer socket ({} total tx bytes verified)",
        ok_samples_checked, total_bytes_verified
    );
}

#[test]
fn test_golden_refuse_mode_writes_nothing_to_socket() {
    let golden_path = get_golden_path();
    let file = File::open(&golden_path).expect("open golden file");
    let reader = BufReader::new(file);

    let mock_server = MockTlsServer::start();
    let (sender, keys) = create_test_mock_sender(&mock_server, SenderMode::Refuse);
    let signer = Arc::new(create_test_signer());

    let test_env = TestEnv::new(0);
    let mut submitter = Submitter::new_test_mock(
        test_env.gate.clone(),
        signer,
        sender,
        Some(keys),
        true,
        SubmitMode::Refuse,
    );

    let mut checked_refuse_cases = 0usize;

    for line_res in reader.lines() {
        let line = line_res.expect("read line");
        let line_trimmed = line.trim();
        if line_trimmed.is_empty() {
            continue;
        }

        let record: Value = serde_json::from_str(line_trimmed).expect("parse json");
        if record.get("expected").and_then(|v| v.as_str()) != Some("ok") {
            continue;
        }

        let inputs_val = &record["inputs"];
        let expected_raw_hex = record["raw_tx_hex"].as_str().expect("missing raw_tx_hex");
        let input = SubmitInput::from_json(inputs_val).expect("parse SubmitInput");

        test_env.gate.set_local_nonce_for_test(input.nonce);

        let requests_before = mock_server.request_count();

        // Submit in Refuse mode
        let outcome = submitter.submit_order(&input).expect("refuse mode submit_order");

        assert!(outcome.refused_by_mode, "must indicate refused_by_mode");
        assert!(outcome.send_outcome.is_none(), "no send outcome in refuse mode");

        // Crucial invariant: zero bytes written to socket!
        let requests_after = mock_server.request_count();
        assert_eq!(
            requests_before, requests_after,
            "refuse mode must NEVER write any bytes to the socket!"
        );

        // However, last_built_request_bytes must accurately contain the exact request
        let built_req = submitter.last_built_request_bytes();
        assert!(!built_req.is_empty(), "request bytes must be pre-formatted");
        let built_str = String::from_utf8_lossy(&built_req);
        let expected_clean_hex = expected_raw_hex.trim_start_matches("0x").to_lowercase();
        assert!(
            built_str.to_lowercase().contains(&expected_clean_hex),
            "built request bytes must contain the formatted raw transaction hex"
        );

        // Clear in-flight and ack for next order
        submitter
            .report_outcome(
                &outcome.order_id,
                OutcomeResult::Success,
                1000,
                Some(input.l2_head_block),
                Some(1),
                serde_json::json!({}),
            )
            .expect("report outcome");

        submitter
            .process_outcome_ack(&OutcomeAck {
                seq: test_env.gate.next_seq(),
                ts_ms: test_env.clock.wall_now_ms(),
                order_id: outcome.order_id.clone(),
                governor_ok: true,
                lease_remaining_orders: 100_000,
                lease_remaining_wei: 1_000_000_000_000_000_000_000,
            })
            .expect("process outcome ack");

        checked_refuse_cases += 1;
        if checked_refuse_cases >= 10 {
            break;
        }
    }

    assert_eq!(mock_server.request_count(), 0, "mock server received 0 requests in refuse mode");
    println!("VERIFIED: Refuse mode verified on {} cases: 0 requests written to socket", checked_refuse_cases);
}
