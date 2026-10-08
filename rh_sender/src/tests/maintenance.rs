use crate::mock_server::MockTlsServer;
use crate::types::{LiveKeys, Mode, SendError, SignedRawTx};
use crate::{Sender, SenderConfig};
use rh_ctl::gate::CheckOrder;
use rh_ctl::test_helpers::TestGateEnv;
use std::time::Duration;

fn sample_test_tx(order_id: &str, nonce: u64) -> SignedRawTx {
    SignedRawTx {
        order_id: order_id.to_string(),
        tx_hash: format!("0x{:0>64x}", nonce + 1),
        nonce,
        raw_bytes: vec![0x02, 0xf8, 0x64, 0x01, (nonce & 0xff) as u8],
        timestamp_max: None,
    }
}

#[test]
fn test_no_healthy_connection_refuses_and_maintenance_reconnects_off_hot_path() {
    let mock_server = MockTlsServer::start();
    let gate_env = TestGateEnv::new(0);
    let cfg = SenderConfig {
        mode: Mode::Live,
        host: "localhost".to_string(),
        port: mock_server.addr().port(),
        enable_keep_alive_pinger: true,
    };

    let keys = LiveKeys::new_test_token();
    let mut sender = Sender::new_test_mock(
        cfg,
        mock_server.addr(),
        mock_server.client_config(),
        Some(keys.clone()),
    )
    .expect("test sender creation failed");

    // Wait for initial warmup (exactly 2 connections)
    for _ in 0..50 {
        if mock_server.handshake_count() == 2 {
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    assert_eq!(
        mock_server.handshake_count(),
        2,
        "initial warmup must establish 2 connections"
    );

    // 1. Initial healthy send
    let tx1 = sample_test_tx("ord_init", 1);
    mock_server.register_tx(&tx1.raw_bytes, &tx1.tx_hash);
    let order1 = CheckOrder {
        order_id: tx1.order_id.clone(),
        quote_block: 100,
        head_block: 100,
        now_unix: 1.0,
        nonce: tx1.nonce,
        worst_case_wei: 1000,
    };
    let permit1 = gate_env.issue_committed_permit(&order1, &tx1.tx_hash);
    let outcome1 = sender.send_raw(&tx1, Some(&keys), &permit1, true);
    assert!(outcome1.is_ok(), "initial send should succeed");

    // 2. Pause maintenance to eliminate race, then simulate connection break on all active connections
    sender.pause_maintenance_for_test();
    sender.mark_all_connections_broken_for_test();

    // In-flight/sender should NOT be halted
    assert!(
        !sender.is_halted(),
        "marking connections broken should not trip halted latch"
    );

    // 3. Immediately test send_raw behavior when no healthy connection exists:
    // - Must refuse with NoHealthyConnection
    // - Must increment no_healthy_connection_count
    // - Must NOT initiate TLS handshake inline
    // - Must NOT retry
    let tx_refused = sample_test_tx("ord_must_refuse", 99);
    let order_refused = CheckOrder {
        order_id: tx_refused.order_id.clone(),
        quote_block: 100,
        head_block: 100,
        now_unix: 1.0,
        nonce: tx_refused.nonce,
        worst_case_wei: 1000,
    };
    let permit_refused = gate_env.issue_committed_permit(&order_refused, &tx_refused.tx_hash);

    let before_refuse_handshakes = mock_server.handshake_count();
    let refuse_res = sender.send_raw(&tx_refused, Some(&keys), &permit_refused, true);

    assert_eq!(
        refuse_res,
        Err(SendError::NoHealthyConnection),
        "Expected NoHealthyConnection when all connections broken, got {:?}",
        refuse_res
    );

    let no_healthy_count = sender.no_healthy_connection_count();
    assert!(
        no_healthy_count >= 1,
        "no_healthy_connection_count must be >= 1, got {no_healthy_count}"
    );

    let after_refuse_handshakes = mock_server.handshake_count();
    assert_eq!(
        before_refuse_handshakes, after_refuse_handshakes,
        "send_raw must NEVER initiate a TLS handshake inline! Handshakes changed: {before_refuse_handshakes} vs {after_refuse_handshakes}"
    );

    // 4. Background maintenance thread resumes, detects broken connections and reconnects OFF hot path
    sender.resume_maintenance_for_test();
    let mut reconnected = false;
    for _ in 0..100 {
        if mock_server.handshake_count() > after_refuse_handshakes {
            reconnected = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    assert!(
        reconnected,
        "Maintenance thread failed to reconnect off hot path! Total handshakes: {}",
        mock_server.handshake_count()
    );

    // Allow new connection to settle
    std::thread::sleep(Duration::from_millis(50));

    // 5. Send succeeds again after background recovery
    let tx_recovered = sample_test_tx("ord_recovered", 100);
    mock_server.register_tx(&tx_recovered.raw_bytes, &tx_recovered.tx_hash);
    let order_recovered = CheckOrder {
        order_id: tx_recovered.order_id.clone(),
        quote_block: 100,
        head_block: 100,
        now_unix: 1.0,
        nonce: tx_recovered.nonce,
        worst_case_wei: 1000,
    };
    let permit_recovered = gate_env.issue_committed_permit(&order_recovered, &tx_recovered.tx_hash);
    let outcome_rec = sender.send_raw(&tx_recovered, Some(&keys), &permit_recovered, true);
    assert!(
        outcome_rec.is_ok(),
        "send_raw should succeed after maintenance reconnect, got {:?}",
        outcome_rec
    );
}

#[test]
fn test_peer_closes_idle_connections_maintenance_heals() {
    let mock_server = MockTlsServer::start();
    let gate_env = TestGateEnv::new(200);
    // Configure mock server to drop idle connections after 50ms
    mock_server.set_close_on_idle(Duration::from_millis(50));

    let cfg = SenderConfig {
        mode: Mode::Live,
        host: "localhost".to_string(),
        port: mock_server.addr().port(),
        enable_keep_alive_pinger: true,
    };

    let keys = LiveKeys::new_test_token();
    let mut sender = Sender::new_test_mock(
        cfg,
        mock_server.addr(),
        mock_server.client_config(),
        Some(keys.clone()),
    )
    .expect("test sender creation failed");

    // Initial send
    let tx1 = sample_test_tx("ord_idle_1", 201);
    mock_server.register_tx(&tx1.raw_bytes, &tx1.tx_hash);
    let order1 = CheckOrder {
        order_id: tx1.order_id.clone(),
        quote_block: 100,
        head_block: 100,
        now_unix: 1.0,
        nonce: tx1.nonce,
        worst_case_wei: 1000,
    };
    let permit1 = gate_env.issue_committed_permit(&order1, &tx1.tx_hash);
    let outcome1 = sender.send_raw(&tx1, Some(&keys), &permit1, true);
    assert!(outcome1.is_ok());

    let handshakes_before = mock_server.handshake_count();

    // Sleep 150ms so peer closes idle connections and maintenance thread reconnects
    std::thread::sleep(Duration::from_millis(200));

    // Wait up to 1s for maintenance thread to re-establish
    for _ in 0..50 {
        if mock_server.handshake_count() > handshakes_before {
            break;
        }
        std::thread::sleep(Duration::from_millis(20));
    }

    assert!(
        mock_server.handshake_count() > handshakes_before,
        "Maintenance thread should have triggered new TLS handshake after peer idle closure"
    );
}

#[test]
fn test_keep_alive_stats_and_connection_snapshots_and_reconnect_count() {
    let mock_server = MockTlsServer::start();
    let cfg = SenderConfig {
        mode: Mode::Refuse,
        host: "localhost".to_string(),
        port: mock_server.addr().port(),
        enable_keep_alive_pinger: true,
    };

    let sender = Sender::new_test_mock(cfg, mock_server.addr(), mock_server.client_config(), None)
        .expect("test sender creation failed");

    // 1. Verify connection snapshots
    let snapshots = sender.connection_snapshots();
    assert!(snapshots[0].is_some(), "slot 0 must be populated");
    assert!(snapshots[1].is_some(), "slot 1 must be populated");

    let snap0 = snapshots[0].as_ref().unwrap();
    let snap1 = snapshots[1].as_ref().unwrap();
    assert_eq!(snap0.connection_idx, 0);
    assert_eq!(snap1.connection_idx, 1);
    assert!(snap0.is_healthy);
    assert!(snap1.is_healthy);
    assert!(
        snap0.tls_handshake_ms > 0.0,
        "handshake time must be positive"
    );
    assert!(
        snap1.tls_handshake_ms > 0.0,
        "handshake time must be positive"
    );
    assert!(snap0.peer_addr.is_some(), "peer_addr must be recorded");

    // 2. Wait for keep-alive pinger (idle threshold in test is 100ms)
    std::thread::sleep(Duration::from_millis(250));

    let stats = sender.keep_alive_stats();
    assert!(
        stats.pings_sent >= 1,
        "keep_alive_stats must record at least 1 ping sent, got {}",
        stats.pings_sent
    );
    assert!(
        stats.method_not_found >= 1,
        "mock sequencer returns -32601 for eth_chainId, expected method_not_found >= 1, got {}",
        stats.method_not_found
    );
    assert_eq!(
        stats.ok_result, 0,
        "ok_result must be 0 when mock returns -32601"
    );
    assert_eq!(stats.other_error, 0, "other_error must be 0");
    assert_eq!(stats.http_error, 0, "http_error must be 0");
    assert_eq!(stats.garbage, 0, "garbage must be 0");
    assert!(
        stats.pings_expected >= 1,
        "pings_expected (ok_result + method_not_found) must be >= 1, got {}",
        stats.pings_expected
    );
    assert_eq!(
        stats.pings_unexpected, 0,
        "keep_alive_stats unexpected count must be 0, got {}",
        stats.pings_unexpected
    );
    assert!(
        stats.rtt_p50_us.is_some(),
        "rtt_p50_us must be calculated when samples > 0"
    );
    assert!(
        stats.rtt_max_us.is_some(),
        "rtt_max_us must be calculated when samples > 0"
    );

    // 3. Reconnect counter check
    assert_eq!(
        sender.reconnect_count(),
        0,
        "initial reconnect count must be 0"
    );
    sender.mark_all_connections_broken_for_test();

    // Allow background maintenance to reconnect broken connections
    let mut reconnected = false;
    for _ in 0..50 {
        if sender.reconnect_count() >= 1 {
            reconnected = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    assert!(
        reconnected,
        "reconnect_count must increment after maintenance reconnect"
    );
}

#[test]
fn test_pinger_treats_method_not_found_as_healthy() {
    let mock_server = MockTlsServer::start();
    let cfg = SenderConfig {
        mode: Mode::Refuse,
        host: "localhost".to_string(),
        port: mock_server.addr().port(),
        enable_keep_alive_pinger: true,
    };

    let sender = Sender::new_test_mock(cfg, mock_server.addr(), mock_server.client_config(), None)
        .expect("test sender creation failed");

    // Wait for at least 1 keep-alive ping (idle threshold in test is 100ms)
    std::thread::sleep(Duration::from_millis(250));

    let stats = sender.keep_alive_stats();
    assert!(
        stats.pings_sent >= 1,
        "pings_sent must be >= 1, got {}",
        stats.pings_sent
    );
    assert!(
        stats.method_not_found >= 1,
        "method_not_found (-32601) must be >= 1, got {}",
        stats.method_not_found
    );
    assert_eq!(stats.ok_result, 0);
    assert_eq!(stats.other_error, 0);
    assert_eq!(stats.http_error, 0);
    assert_eq!(stats.garbage, 0);
    assert_eq!(stats.pings_unexpected, 0);

    // Connections must remain healthy despite receiving -32601
    let snapshots = sender.connection_snapshots();
    assert!(snapshots[0].is_some());
    assert!(snapshots[1].is_some());
    assert!(snapshots[0].as_ref().unwrap().is_healthy);
    assert!(snapshots[1].as_ref().unwrap().is_healthy);
}

#[test]
fn test_pinger_counts_http_error_and_garbage_as_failure() {
    let mock_server = MockTlsServer::start();
    let cfg = SenderConfig {
        mode: Mode::Refuse,
        host: "localhost".to_string(),
        port: mock_server.addr().port(),
        enable_keep_alive_pinger: true,
    };

    // Configure mock server to return HTTP 500
    mock_server.set_response_mode(crate::mock_server::MockServerResponse::HttpStatus(
        500,
        "Internal Server Error".to_string(),
    ));

    let sender = Sender::new_test_mock(cfg, mock_server.addr(), mock_server.client_config(), None)
        .expect("test sender creation failed");

    // Wait for keep-alive ping under HTTP 500
    std::thread::sleep(Duration::from_millis(250));

    let stats = sender.keep_alive_stats();
    assert!(
        stats.http_error >= 1,
        "http_error must be >= 1 after HTTP 500 response, got {}",
        stats.http_error
    );
    assert!(
        stats.pings_unexpected >= 1,
        "pings_unexpected must be >= 1 after HTTP 500 response, got {}",
        stats.pings_unexpected
    );

    // Now switch mock server to return garbage JSON body with HTTP 200
    mock_server.set_response_mode(crate::mock_server::MockServerResponse::FixedJson(
        "<html>not jsonrpc</html>".to_string(),
    ));

    // Wait for subsequent ping under garbage response
    std::thread::sleep(Duration::from_millis(250));

    let stats2 = sender.keep_alive_stats();
    assert!(
        stats2.garbage >= 1,
        "garbage must be >= 1 after non-JSON response, got {}",
        stats2.garbage
    );
    assert!(
        stats2.pings_unexpected > stats.pings_unexpected,
        "pings_unexpected must increment after garbage response, got before={} after={}",
        stats.pings_unexpected,
        stats2.pings_unexpected
    );
}
