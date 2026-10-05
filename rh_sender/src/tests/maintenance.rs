use crate::mock_server::MockTlsServer;
use crate::types::{GatePermit, LiveKeys, Mode, SendError, SignedRawTx};
use crate::{Sender, SenderConfig};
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
    assert_eq!(mock_server.handshake_count(), 2, "initial warmup must establish 2 connections");

    let permit = GatePermit::new_test_permit(true, "permit_maint_01");

    // 1. Initial healthy send
    let tx1 = sample_test_tx("ord_init", 1);
    mock_server.register_tx(&tx1.raw_bytes, &tx1.tx_hash);
    let outcome1 = sender.send_raw(&tx1, Some(&keys), &permit, true);
    assert!(outcome1.is_ok(), "initial send should succeed");

    // 2. Simulate connection break on all active connections (e.g. peer closed)
    sender.mark_all_connections_broken_for_test();

    // In-flight/sender should NOT be halted
    assert!(!sender.is_halted(), "marking connections broken should not trip halted latch");

    // 3. Immediately test send_raw behavior when no healthy connection exists:
    // - Must refuse with NoHealthyConnection
    // - Must increment no_healthy_connection_count
    // - Must NOT initiate TLS handshake inline
    // - Must NOT retry
    let tx_refused = sample_test_tx("ord_must_refuse", 99);
    let before_refuse_handshakes = mock_server.handshake_count();
    let refuse_res = sender.send_raw(&tx_refused, Some(&keys), &permit, true);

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

    // 4. Background maintenance thread detects broken connections and reconnects OFF hot path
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
    let outcome_rec = sender.send_raw(&tx_recovered, Some(&keys), &permit, true);
    assert!(
        outcome_rec.is_ok(),
        "send_raw should succeed after maintenance reconnect, got {:?}",
        outcome_rec
    );
}

#[test]
fn test_peer_closes_idle_connections_maintenance_heals() {
    let mock_server = MockTlsServer::start();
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

    let permit = GatePermit::new_test_permit(true, "permit_idle_01");

    // Initial send
    let tx1 = sample_test_tx("ord_idle_1", 201);
    mock_server.register_tx(&tx1.raw_bytes, &tx1.tx_hash);
    let outcome1 = sender.send_raw(&tx1, Some(&keys), &permit, true);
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
