#[cfg(feature = "test-mock")]
use crate::mock_server::{MockServerResponse, MockTlsServer};
#[cfg(feature = "test-mock")]
use crate::types::{LiveKeys, SendError};
use crate::types::Mode;
use crate::{Sender, SenderConfig, SenderConfigError, SignedRawTx, ALLOWED_HOST, ALLOWED_PORT};
use rh_ctl::gate::CheckOrder;
#[cfg(feature = "test-mock")]
use rh_ctl::test_helpers::TestGateEnv;
#[cfg(feature = "test-mock")]
use std::time::Duration;

#[allow(dead_code)]
fn sample_signed_tx(order_id: &str, nonce: u64) -> SignedRawTx {
    SignedRawTx {
        order_id: order_id.to_string(),
        tx_hash: "0xabcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890".to_string(),
        nonce,
        raw_bytes: vec![0x02, 0xf8, 0x70, 0x82, 0x12, 0x37],
        timestamp_max: None,
    }
}

#[allow(dead_code)]
fn make_order(tx: &SignedRawTx) -> CheckOrder {
    CheckOrder {
        order_id: tx.order_id.clone(),
        quote_block: 100,
        head_block: 100,
        now_unix: 1.0,
        nonce: tx.nonce,
        worst_case_wei: 1000,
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

#[cfg(feature = "test-mock")]
#[test]
fn test_refuse_mode_builds_exact_request_bytes_and_never_writes() {
    let mock_server = MockTlsServer::start();
    let gate_env = TestGateEnv::new(10);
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
    let order = make_order(&tx);
    let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);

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

#[cfg(feature = "test-mock")]
#[test]
fn test_live_mode_refuses_without_keys() {
    let mock_server = MockTlsServer::start();
    let gate_env = TestGateEnv::new(11);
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
    let order = make_order(&tx);
    let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);

    let res = sender.send_raw(&tx, None, &permit, true);
    match res {
        Err(SendError::Refused(reason)) => {
            assert!(
                reason.contains("missing LiveKeys token"),
                "expected refusal for missing keys, got: {reason}"
            );
        }
        _ => panic!("expected Refused error, got {:?}", res),
    }

    assert_eq!(mock_server.request_count(), 0);
}

#[cfg(feature = "test-mock")]
#[test]
fn test_live_mode_refuses_without_cli_confirmed() {
    let mock_server = MockTlsServer::start();
    let gate_env = TestGateEnv::new(12);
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
    let order = make_order(&tx);
    let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);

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

#[cfg(feature = "test-mock")]
#[test]
fn test_live_mode_refuses_with_uncommitted_or_mismatched_permit() {
    let mock_server = MockTlsServer::start();
    let gate_env = TestGateEnv::new(13);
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
    let check_order = make_order(&tx);

    // Case 1: uncommitted permit
    {
        gate_env.refresh_nonce_snapshot(check_order.nonce);
        let uncommitted_permit = gate_env.gate.check_and_reserve(&check_order).unwrap();
        let res = sender.send_raw(&tx, Some(&keys), &uncommitted_permit, true);
        match res {
            Err(SendError::Refused(reason)) => {
                assert!(reason.contains("permit is not committed"));
            }
            _ => panic!("expected Refused with uncommitted permit, got {:?}", res),
        }
    }

    // Case 2: tx_hash mismatch
    gate_env.refresh_nonce_snapshot(check_order.nonce);
    let mut permit_wrong_hash = gate_env.gate.check_and_reserve(&check_order).unwrap();
    gate_env.gate.commit_sent(&mut permit_wrong_hash, "0xwronghash".to_string(), 1000).unwrap();
    let res = sender.send_raw(&tx, Some(&keys), &permit_wrong_hash, true);
    match res {
        Err(SendError::Refused(reason)) => {
            assert!(reason.contains("tx_hash"));
        }
        _ => panic!("expected Refused with tx_hash mismatch, got {:?}", res),
    }
    gate_env.complete_order(&tx.order_id);

    // Case 3: order_id mismatch
    let tx_other_order = sample_signed_tx("ord_other_id", 14);
    let order_other = make_order(&tx_other_order);
    let permit_for_other = gate_env.issue_committed_permit(&order_other, &tx_other_order.tx_hash);
    let res = sender.send_raw(&tx, Some(&keys), &permit_for_other, true);
    match res {
        Err(SendError::Refused(reason)) => {
            assert!(reason.contains("order_id"));
        }
        _ => panic!("expected Refused with order_id mismatch, got {:?}", res),
    }

    assert_eq!(mock_server.request_count(), 0);
}

#[cfg(feature = "test-mock")]
#[test]
fn test_halted_latch_prevents_subsequent_sends() {
    let mock_server = MockTlsServer::start();
    let gate_env = TestGateEnv::new(14);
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
    assert!(!latch.is_halted());

    // Trip the latch
    latch.trip("manual test trip");
    assert!(sender.is_halted());

    let tx = sample_signed_tx("ord_halted", 14);
    let order = make_order(&tx);
    let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);

    let res = sender.send_raw(&tx, Some(&keys), &permit, true);
    match res {
        Err(SendError::Halted(reason)) => {
            assert!(reason.contains("sender is halted"));
        }
        _ => panic!("expected SendError::Halted, got {:?}", res),
    }
}

#[cfg(feature = "test-mock")]
#[test]
fn test_gate_permit_unforgeable_binding() {
    let gate_env = TestGateEnv::new(20);
    let tx = sample_signed_tx("order_123", 20);
    let order = make_order(&tx);
    let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);
    assert!(permit.is_committed());
    assert_eq!(permit.order_id(), "order_123");
    assert_eq!(permit.committed_tx_hash(), Some(tx.tx_hash.as_str()));
    assert_eq!(permit.worst_case_wei(), 1000);
}

#[cfg(feature = "test-mock")]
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

    // Wait for warmup handshake
    for _ in 0..50 {
        if mock_server.handshake_count() == 2 {
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }

    let gate_env = TestGateEnv::new(15);
    let tx = sample_signed_tx("ord_err_trip", 15);
    mock_server.register_tx(&tx.raw_bytes, &tx.tx_hash);
    let order = make_order(&tx);
    let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);

    let outcome = sender.send_raw(&tx, Some(&keys), &permit, true);
    assert!(outcome.is_ok(), "send_raw should successfully write request");

    // Reader should process the unexpected error and trip the latch
    let mut tripped = false;
    for _ in 0..100 {
        if sender.is_halted() {
            tripped = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }

    assert!(tripped, "reader loop must trip halted latch on error response");
}

/// Defense in depth: a build that carries test bypasses (cfg(test) / feature test-mock) must never
/// construct a LIVE sender through the production constructor, even for the allowed endpoint.
#[test]
fn test_sender_new_live_refused_when_test_bypasses_compiled() {
    #[allow(clippy::assertions_on_constants)]
    {
        assert!(crate::TEST_BYPASSES_COMPILED);
    }
    let cfg = SenderConfig {
        mode: Mode::Live,
        host: ALLOWED_HOST.to_string(),
        port: ALLOWED_PORT,
        enable_keep_alive_pinger: false,
    };
    let res = Sender::new(cfg, None);
    assert!(
        matches!(res, Err(SenderConfigError::TestBypassesCompiled)),
        "expected TestBypassesCompiled, got {:?}",
        res.err()
    );
}
