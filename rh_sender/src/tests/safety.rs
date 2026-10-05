use crate::mock_server::{MockServerResponse, MockTlsServer};
use crate::types::{CtlGateIssuer, GatePermit, LiveKeys, Mode, MockPermit, SendError};
use crate::{Sender, SenderConfig, SenderConfigError, SignedRawTx, ALLOWED_HOST, ALLOWED_PORT};
use std::time::Duration;

fn sample_signed_tx(order_id: &str, nonce: u64) -> SignedRawTx {
    SignedRawTx {
        order_id: order_id.to_string(),
        tx_hash: "0xabcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890".to_string(),
        nonce,
        raw_bytes: vec![0x02, 0xf8, 0x70, 0x82, 0x12, 0x37],
        timestamp_max: None,
    }
}

#[test]
fn test_endpoint_allow_list_rejections() {
    // 1. Wrong host
    let cfg_bad_host = SenderConfig {
        mode: Mode::Refuse,
        host: "evil-sequencer.attacker.com".to_string(),
        port: 443,
        enable_keep_alive_pinger: false,
    };
    match Sender::new(cfg_bad_host, None) {
        Err(SenderConfigError::DisallowedHost(h)) => {
            assert_eq!(h, "evil-sequencer.attacker.com");
        }
        res => panic!("expected DisallowedHost error, got {:?}", res.err()),
    }

    // 2. Wrong port
    let cfg_bad_port = SenderConfig {
        mode: Mode::Refuse,
        host: ALLOWED_HOST.to_string(),
        port: 8545,
        enable_keep_alive_pinger: false,
    };
    match Sender::new(cfg_bad_port, None) {
        Err(SenderConfigError::DisallowedPort(p)) => {
            assert_eq!(p, 8545);
        }
        res => panic!("expected DisallowedPort error, got {:?}", res.err()),
    }

    // 3. Right host and port constants
    assert_eq!(ALLOWED_HOST, "sequencer.mainnet.chain.robinhood.com");
    assert_eq!(ALLOWED_PORT, 443);
}

#[test]
fn test_refuse_mode_builds_exact_request_bytes_and_never_writes() {
    let mock_server = MockTlsServer::start();
    let cfg = SenderConfig {
        mode: Mode::Refuse,
        host: "localhost".to_string(),
        port: mock_server.addr().port(),
        enable_keep_alive_pinger: false,
    };

    let mut sender = Sender::new_test_mock(
        cfg,
        mock_server.addr(),
        mock_server.client_config(),
        None,
    )
    .expect("test sender creation failed");

    let tx = sample_signed_tx("ord_refuse_001", 10);
    let permit = GatePermit::new_test_permit(true, "permit_ok");

    let res = sender.send_raw(&tx, None, &permit, false);
    match res {
        Err(SendError::Refused(reason)) => {
            assert!(
                reason.contains("refuse mode"),
                "expected refusal reason containing 'refuse mode', got {reason}"
            );
        }
        _ => panic!("expected SendError::Refused, got {:?}", res),
    }

    // Assert exact request bytes were built
    let built_bytes = sender.last_built_request_bytes();
    assert!(!built_bytes.is_empty(), "request bytes must be built in refuse mode");
    let built_str = String::from_utf8_lossy(&built_bytes);
    assert!(built_str.starts_with("POST / HTTP/1.1\r\n"));
    assert!(built_str.contains("Connection: keep-alive\r\n"));
    assert!(built_str.contains("02f870821237"));

    // Assert that mock server received ZERO transaction requests (only 0 or keep-alives)
    assert_eq!(
        mock_server.request_count(),
        0,
        "refuse mode must never write any bytes to the socket"
    );
}

#[test]
fn test_live_mode_refuses_without_keys() {
    let mock_server = MockTlsServer::start();
    let cfg = SenderConfig {
        mode: Mode::Live,
        host: "localhost".to_string(),
        port: mock_server.addr().port(),
        enable_keep_alive_pinger: false,
    };

    let mut sender = Sender::new_test_mock(
        cfg,
        mock_server.addr(),
        mock_server.client_config(),
        None, // no keys stored
    )
    .expect("test sender creation failed");

    let tx = sample_signed_tx("ord_live_no_keys", 11);
    let permit = GatePermit::new_test_permit(true, "permit_ok");

    let res = sender.send_raw(&tx, None, &permit, true);
    match res {
        Err(SendError::Refused(reason)) => {
            assert!(reason.contains("missing LiveKeys token"));
        }
        _ => panic!("expected Refused with missing LiveKeys, got {:?}", res),
    }

    assert_eq!(mock_server.request_count(), 0);
}

#[test]
fn test_live_mode_refuses_without_cli_confirmation() {
    let mock_server = MockTlsServer::start();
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

    let tx = sample_signed_tx("ord_live_no_cli", 12);
    let permit = GatePermit::new_test_permit(true, "permit_ok");

    // cli_confirmed = false
    let res = sender.send_raw(&tx, Some(&keys), &permit, false);
    match res {
        Err(SendError::Refused(reason)) => {
            assert!(reason.contains("missing CLI confirmation flag"));
        }
        _ => panic!("expected Refused with missing CLI flag, got {:?}", res),
    }

    assert_eq!(mock_server.request_count(), 0);
}

#[test]
fn test_live_mode_refuses_with_invalid_permit() {
    let mock_server = MockTlsServer::start();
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

    let tx = sample_signed_tx("ord_live_bad_permit", 13);
    let invalid_permit = GatePermit::new_test_permit(false, "expired_lease_permit");

    let res = sender.send_raw(&tx, Some(&keys), &invalid_permit, true);
    match res {
        Err(SendError::Refused(reason)) => {
            assert!(reason.contains("expired_lease_permit"));
            assert!(reason.contains("invalid"));
        }
        _ => panic!("expected Refused with invalid permit, got {:?}", res),
    }

    assert_eq!(mock_server.request_count(), 0);
}

#[test]
fn test_halted_latch_prevents_subsequent_sends() {
    let mock_server = MockTlsServer::start();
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

    let latch = sender.halted_latch();
    assert!(!sender.is_halted());

    // Trip the latch
    latch.trip();
    assert!(sender.is_halted());

    let tx = sample_signed_tx("ord_halted", 14);
    let permit = GatePermit::new_test_permit(true, "permit_ok");

    let res = sender.send_raw(&tx, Some(&keys), &permit, true);
    match res {
        Err(SendError::Halted(reason)) => {
            assert!(reason.contains("sender is halted"));
        }
        _ => panic!("expected SendError::Halted, got {:?}", res),
    }
}

#[test]
fn test_s1_mock_permit_converts_to_gate_permit() {
    let mock_permit = MockPermit::new(true, "permit_s1");
    let gate_permit = mock_permit.into_gate_permit();
    assert!(gate_permit.is_valid());
    assert_eq!(gate_permit.permit_id(), "permit_s1");
}

#[test]
fn test_s3_gate_issuer_minting_and_sealed_integrity() {
    let issuer = CtlGateIssuer;
    let permit = GatePermit::from_gate(
        &issuer,
        "permit_s3_valid".to_string(),
        "order_123".to_string(),
        500_000_000_000,
        1_000_000,
    );
    assert!(permit.is_valid());
    assert_eq!(permit.permit_id(), "permit_s3_valid");
    assert_eq!(permit.order_id(), "order_123");
    assert_eq!(permit.worst_case_wei(), 500_000_000_000);
    assert_eq!(permit.issued_mono_ns(), 1_000_000);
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

    let permit = GatePermit::new_test_permit(true, "permit_live");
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

