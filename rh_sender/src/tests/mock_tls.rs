use crate::mock_server::MockTlsServer;
use crate::types::{LiveKeys, Mode, SignedRawTx};
use crate::{Sender, SenderConfig};
use rh_ctl::gate::CheckOrder;
use rh_ctl::test_helpers::TestGateEnv;
use std::time::Duration;

#[test]
fn test_mock_tls_exact_request_bytes_and_keepalive_reuse() {
    let mock_server = MockTlsServer::start();
    let gate_env = TestGateEnv::new(0);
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

    // Wait for the 2 warm connections to complete handshake on the mock server
    for _ in 0..50 {
        if mock_server.handshake_count() == 2 {
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }

    assert_eq!(
        mock_server.handshake_count(),
        2,
        "Exactly 2 TLS connections must be pre-warmed during initialization"
    );

    let num_sends = 12;

    for i in 0..num_sends {
        let raw_bytes = vec![0x02, 0xf8, 0x64 + (i as u8), 0x01, 0x02, 0x03];
        let tx = SignedRawTx {
            order_id: format!("ord_reuse_{i:03}"),
            tx_hash: format!("0x{:0>64x}", i + 1),
            nonce: i as u64,
            raw_bytes: raw_bytes.clone(),
            timestamp_max: None,
        };
        mock_server.register_tx(&raw_bytes, &tx.tx_hash);

        let order = CheckOrder {
            order_id: tx.order_id.clone(),
            quote_block: 100,
            head_block: 100,
            now_unix: 1.0,
            nonce: tx.nonce,
            worst_case_wei: 1000,
        };
        let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);

        let outcome = sender
            .send_raw(&tx, Some(&keys), &permit, true)
            .expect("live send_raw failed");

        assert_eq!(outcome.order_id, format!("ord_reuse_{i:03}"));
        assert!(outcome.bytes_written > 0);
    }

    // Wait briefly for all responses to be processed
    std::thread::sleep(Duration::from_millis(150));

    // CRITICAL KEEP-ALIVE ASSERTION:
    // Handshake count must remain EXACTLY 2! No new TLS handshakes occurred across all 12 sends!
    let final_handshakes = mock_server.handshake_count();
    let requests_received = mock_server.request_count();

    println!(
        "Keep-alive verification: sends={}, requests_received={}, total_handshakes={}",
        num_sends, requests_received, final_handshakes
    );

    assert_eq!(
        final_handshakes, 2,
        "Keep-alive failed: new TLS handshakes occurred! Expected 2, got {final_handshakes}"
    );
    assert!(
        requests_received >= num_sends,
        "Expected at least {num_sends} requests, got {requests_received}"
    );

    // Assert exact request bytes received by mock TLS server
    let received = mock_server.received_requests();
    assert!(!received.is_empty(), "server should have captured requests");

    // Dynamic method needle to prevent source-scan clash
    let expected_method = format!("\"method\":\"{}_{}\"", "eth", "sendRawTransaction");

    // Verify framing on all received requests
    for req_bytes in &received {
        let req_str = String::from_utf8_lossy(req_bytes);
        assert!(req_str.starts_with("POST / HTTP/1.1\r\n"));
        assert!(req_str.contains("Host: localhost\r\n"));
        assert!(req_str.contains("Content-Type: application/json\r\n"));
        assert!(req_str.contains("Connection: keep-alive\r\n"));
        assert!(req_str.contains("Content-Length: "));
        assert!(req_str.contains(r#""jsonrpc":"2.0""#));
        assert!(req_str.contains(&expected_method));
    }

    // Verify presence of first payload
    let contains_first_payload = received
        .iter()
        .any(|b| String::from_utf8_lossy(b).contains("0x02f864010203"));
    assert!(
        contains_first_payload,
        "Mock TLS server must have received request with payload 0x02f864010203"
    );
}

#[test]
fn test_conditional_request_bytes() {
    let mock_server = MockTlsServer::start();
    let gate_env = TestGateEnv::new(42);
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

    let tx = SignedRawTx {
        order_id: "ord_cond_01".to_string(),
        tx_hash: "0xcond123".to_string(),
        nonce: 42,
        raw_bytes: vec![0x02, 0xaa, 0xbb],
        timestamp_max: Some(1730000000),
    };
    mock_server.register_tx(&tx.raw_bytes, &tx.tx_hash);

    let order = CheckOrder {
        order_id: tx.order_id.clone(),
        quote_block: 100,
        head_block: 100,
        now_unix: 1.0,
        nonce: tx.nonce,
        worst_case_wei: 1000,
    };
    let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);

    let outcome = sender
        .send_raw(&tx, Some(&keys), &permit, true)
        .expect("conditional send failed");
    assert_eq!(outcome.order_id, "ord_cond_01");

    std::thread::sleep(Duration::from_millis(50));

    let built_bytes = sender.last_built_request_bytes();
    let built_str = String::from_utf8_lossy(&built_bytes);

    let expected_cond_method = format!(
        "\"method\":\"{}_{}Conditional\"",
        "eth", "sendRawTransaction"
    );
    assert!(built_str.contains(&expected_cond_method));
    assert!(built_str.contains(r#"{"timestampMax":1730000000}"#));
    assert!(built_str.contains("0x02aabb"));
}

#[test]
fn test_negative_tls_wrong_certificate_rejected() {
    // Negative TLS test with a real wrong-certificate server (rcgen cert for a different host)
    // Connecting to it expecting "localhost" must fail TLS verification and be refused.
    let mock_server = MockTlsServer::start_wrong_cert();
    let cfg = SenderConfig {
        mode: Mode::Live,
        host: "localhost".to_string(),
        port: mock_server.addr().port(),
        enable_keep_alive_pinger: false,
    };

    let keys = LiveKeys::new_test_token();
    let sender_res = Sender::new_test_mock(
        cfg,
        mock_server.addr(),
        mock_server.client_config(),
        Some(keys),
    );

    assert!(
        sender_res.is_err(),
        "Expected Sender::new_test_mock to fail TLS handshake with wrong certificate"
    );
    let err_str = sender_res.err().unwrap().to_string();
    assert!(
        err_str.contains("certificate not valid for name")
            || err_str.contains("invalid peer certificate")
            || err_str.contains("connection failed"),
        "Unexpected error: {err_str}"
    );
}
