//! Exhaustive response classification table test and live reader latch verification.

use rh_sender::classify::classify_response;
use rh_sender::mock_server::{MockServerResponse, MockTlsServer};
use rh_sender::{LiveKeys, Mode, MockPermit, SendError, Sender, SenderConfig, SignedRawTx};
use std::time::Duration;

struct TestCase {
    name: &'static str,
    http_status: u16,
    body: &'static str,
    expected_tx_hash: &'static str,
    expected_classification_name: &'static str,
    expected_halt: bool,
}

#[test]
fn test_response_classification_table() {
    let cases = vec![
        TestCase {
            name: "ok_standard_result",
            http_status: 200,
            body: r#"{"jsonrpc":"2.0","id":1,"result":"0x1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef"}"#,
            expected_tx_hash: "0x1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef",
            expected_classification_name: "ok",
            expected_halt: false,
        },
        TestCase {
            name: "conditional_rejected_conditions_not_satisfied",
            http_status: 200,
            body: r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"execution conditions not satisfied"}}"#,
            expected_tx_hash: "0x1234",
            expected_classification_name: "conditional_rejected",
            expected_halt: false,
        },
        TestCase {
            name: "conditional_rejected_options_check_failed",
            http_status: 200,
            body: r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32003,"message":"options check failed: timestampMax passed"}}"#,
            expected_tx_hash: "0x1234",
            expected_classification_name: "conditional_rejected",
            expected_halt: false,
        },
        TestCase {
            name: "nonce_too_low",
            http_status: 200,
            body: r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"nonce too low: next nonce 45, tx nonce 42"}}"#,
            expected_tx_hash: "0x1234",
            expected_classification_name: "nonce_too_low",
            expected_halt: true,
        },
        TestCase {
            name: "already_known_pool_conflict",
            http_status: 200,
            body: r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"already known"}}"#,
            expected_tx_hash: "0x1234",
            expected_classification_name: "already_known",
            expected_halt: true,
        },
        TestCase {
            name: "already_known_replacement_transaction",
            http_status: 200,
            body: r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"replacement transaction underpriced"}}"#,
            expected_tx_hash: "0x1234",
            expected_classification_name: "already_known",
            expected_halt: true,
        },
        TestCase {
            name: "insufficient_funds_for_gas",
            http_status: 200,
            body: r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"insufficient funds for gas * price + value"}}"#,
            expected_tx_hash: "0x1234",
            expected_classification_name: "insufficient_funds",
            expected_halt: true,
        },
        TestCase {
            name: "garbage_http_502_bad_gateway",
            http_status: 502,
            body: "<html><body>502 Bad Gateway</body></html>",
            expected_tx_hash: "0x1234",
            expected_classification_name: "garbage",
            expected_halt: true,
        },
        TestCase {
            name: "garbage_malformed_json",
            http_status: 200,
            body: "{not valid json at all",
            expected_tx_hash: "0x1234",
            expected_classification_name: "garbage",
            expected_halt: true,
        },
        TestCase {
            name: "garbage_tx_hash_mismatch",
            http_status: 200,
            body: r#"{"jsonrpc":"2.0","id":1,"result":"0xdeadbeefdeadbeef"}"#,
            expected_tx_hash: "0xcafe",
            expected_classification_name: "garbage",
            expected_halt: true,
        },
    ];

    println!("\n=================== RESPONSE CLASSIFICATION TABLE ===================");
    println!("{:<40} | {:<20} | {:<10}", "CASE", "CLASSIFICATION", "HALTED");
    println!("---------------------------------------------------------------------");

    for c in &cases {
        let classification = classify_response(c.http_status, c.body, c.expected_tx_hash);
        let actual_name = classification.as_str();
        let actual_halt = classification.should_halt();

        println!(
            "{:<40} | {:<20} | {:<10}",
            c.name, actual_name, actual_halt
        );

        assert_eq!(
            actual_name, c.expected_classification_name,
            "Case '{}' expected classification '{}', got '{}'",
            c.name, c.expected_classification_name, actual_name
        );
        assert_eq!(
            actual_halt, c.expected_halt,
            "Case '{}' expected halt={}, got {}",
            c.name, c.expected_halt, actual_halt
        );
    }
    println!("=====================================================================\n");
}

#[test]
fn test_unexpected_response_trips_halt_latch_in_reader() {
    let mock_server = MockTlsServer::start();
    // Configure mock server to respond with nonce_too_low
    mock_server.set_response_mode(MockServerResponse::FixedJson(
        r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"nonce too low"}}"#.to_string(),
    ));

    let cfg = SenderConfig {
        mode: Mode::Live,
        host: "localhost".to_string(),
        port: mock_server.addr().port(),
        enable_keep_alive_pinger: false,
    };

    let keys = LiveKeys::new_test_token();
    let mut sender = Sender::new_test_mock(
        cfg,
        mock_server.addr(),
        mock_server.client_config(),
        Some(keys.clone()),
    )
    .expect("test sender creation failed");

    let permit = MockPermit::new(true, "permit_live");
    let tx1 = SignedRawTx {
        order_id: "ord_fail_01".to_string(),
        tx_hash: "0xfail1".to_string(),
        nonce: 1,
        raw_bytes: vec![0x02, 0x01],
        timestamp_max: None,
    };

    // First send executes
    assert!(!sender.is_halted());
    sender
        .send_raw(&tx1, Some(&keys), &permit, true)
        .expect("initial send succeeds writing");

    // Wait for reader thread to process response
    std::thread::sleep(Duration::from_millis(150));

    // Sender MUST now be latched halted!
    assert!(
        sender.is_halted(),
        "Unexpected response (nonce_too_low) must trip halted latch!"
    );

    // Second send MUST fail immediately due to halted latch
    let tx2 = SignedRawTx {
        order_id: "ord_fail_02".to_string(),
        tx_hash: "0xfail2".to_string(),
        nonce: 2,
        raw_bytes: vec![0x02, 0x02],
        timestamp_max: None,
    };

    let res2 = sender.send_raw(&tx2, Some(&keys), &permit, true);
    match res2 {
        Err(SendError::Halted(_)) => {}
        _ => panic!("Expected SendError::Halted on second send, got {:?}", res2),
    }
}
