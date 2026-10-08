#[cfg(feature = "test-mock")]
use crate::broadcast::{BroadcastConfig, BroadcastEndpointConfig};
#[cfg(feature = "test-mock")]
use crate::mock_server::{MockServerResponse, MockTlsServer};
use crate::types::Mode;
#[cfg(feature = "test-mock")]
use crate::types::{LiveKeys, SendError};
use crate::{ALLOWED_HOST, ALLOWED_PORT, Sender, SenderConfig, SenderConfigError, SignedRawTx};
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

    let mut sender =
        Sender::new_test_mock(cfg, mock_server.addr(), mock_server.client_config(), None)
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
    assert!(
        !built_bytes.is_empty(),
        "request bytes must be built in refuse mode"
    );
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
    gate_env
        .gate
        .commit_sent(&mut permit_wrong_hash, "0xwronghash".to_string(), 1000)
        .unwrap();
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
    assert!(
        outcome.is_ok(),
        "send_raw should successfully write request"
    );

    // Reader should process the unexpected error and trip the latch
    let mut tripped = false;
    for _ in 0..100 {
        if sender.is_halted() {
            tripped = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }

    assert!(
        tripped,
        "reader loop must trip halted latch on error response"
    );
}

#[cfg(feature = "test-mock")]
#[test]
fn explicit_parallel_route_uses_one_committed_permit_and_halts_ambiguous_failure() {
    use crate::mock_server::MockTlsServer;

    let old_socket = MockTlsServer::start();
    let first = MockTlsServer::start();
    let second = MockTlsServer::start();
    let cfg = SenderConfig {
        mode: Mode::Live,
        host: "localhost".to_string(),
        port: old_socket.addr().port(),
        enable_keep_alive_pinger: false,
    };
    let keys = LiveKeys::new_test_token();
    let mut sender = Sender::new_test_mock(
        cfg,
        old_socket.addr(),
        old_socket.client_config(),
        Some(keys.clone()),
    )
    .expect("sender setup");
    let broadcast_config = BroadcastConfig {
        endpoints: vec![
            BroadcastEndpointConfig {
                url: format!("https://127.0.0.1:{}/", first.addr().port()),
                url_env: None,
                api_key_file: None,
                api_key_header: crate::broadcast::ApiKeyHeader::default(),
                auth_header_env: None,
                auth_value_env: None,
                provider: crate::broadcast::BroadcastProvider::Generic,
                provider_region: None,
                min_start_interval_ms: None,
                timeout_ms: 500,
            },
            BroadcastEndpointConfig {
                url: format!("https://127.0.0.1:{}/", second.addr().port()),
                url_env: None,
                api_key_file: None,
                api_key_header: crate::broadcast::ApiKeyHeader::default(),
                auth_header_env: None,
                auth_value_env: None,
                provider: crate::broadcast::BroadcastProvider::Generic,
                provider_region: None,
                min_start_interval_ms: None,
                timeout_ms: 500,
            },
        ],
    };
    sender
        .enable_parallel_broadcast_test(
            broadcast_config,
            vec![
                first.certificate_der_for_test(),
                second.certificate_der_for_test(),
            ],
        )
        .expect("explicit test endpoints");

    let gate_env = TestGateEnv::new(73);
    let tx = sample_signed_tx("ord_parallel", 73);
    first.register_tx(&tx.raw_bytes, &tx.tx_hash);
    second.register_tx(&tx.raw_bytes, &tx.tx_hash);
    let order = make_order(&tx);
    let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);
    let result = sender
        .send_raw(&tx, Some(&keys), &permit, true)
        .unwrap_or_else(|error| {
            panic!(
                "accepted broadcast failed: {error}; observations={:?}",
                sender.broadcast_observations()
            )
        });
    assert!(result.broadcast_endpoint_idx.is_some());
    assert_eq!(
        result.bytes_written, 0,
        "blocking HTTP client does not claim socket-byte precision"
    );
    assert_eq!(
        result.payload_bytes,
        Some(sender.last_built_request_bytes().len())
    );
    assert_eq!(
        old_socket.request_count(),
        0,
        "explicit route must not also write the legacy socket"
    );
    assert!(!sender.is_halted());

    let first_body = first.received_requests();
    let second_body = second.received_requests();
    assert!(first_body.len() + second_body.len() >= 1);
    let expected_body = sender.last_built_request_bytes();
    for request in first_body.iter().chain(second_body.iter()) {
        let actual = std::str::from_utf8(request)
            .unwrap()
            .split_once("\r\n\r\n")
            .unwrap()
            .1;
        assert_eq!(actual.as_bytes(), expected_body.as_slice());
    }

    first.set_response_mode(MockServerResponse::FixedJson(
        r#"{"jsonrpc":"2.0","id":999,"result":"0x0000000000000000000000000000000000000000000000000000000000000000"}"#.to_string(),
    ));
    second.set_response_mode(MockServerResponse::FixedJson(
        r#"{"jsonrpc":"2.0","id":999,"result":"0x0000000000000000000000000000000000000000000000000000000000000000"}"#.to_string(),
    ));
    let tx_fail = sample_signed_tx("ord_parallel_fail", 74);
    let order_fail = make_order(&tx_fail);
    let permit_fail = gate_env.issue_committed_permit(&order_fail, &tx_fail.tx_hash);
    assert!(matches!(
        sender.send_raw(&tx_fail, Some(&keys), &permit_fail, true),
        Err(SendError::BroadcastAmbiguous(_))
    ));
    assert!(
        sender.is_halted(),
        "all endpoint failures after permit commit must halt as ambiguous"
    );
    let total_requests = first.request_count() + second.request_count();
    assert!(matches!(
        sender.send_raw(&tx_fail, Some(&keys), &permit_fail, true),
        Err(SendError::Halted(_))
    ));
    assert_eq!(
        first.request_count() + second.request_count(),
        total_requests,
        "halted retry must not fan out or reuse the committed nonce"
    );
}

/// Kills M18: after pre-write point, set shutdown -> write must not happen.
#[cfg(feature = "test-mock")]
#[test]
fn test_m18_shutdown_requested_before_write_refuses_and_does_not_write() {
    use rh_ctl::Clock;
    use std::sync::Arc;
    use std::sync::atomic::{AtomicBool, Ordering};

    let mock_server = MockTlsServer::start();
    mock_server.set_response_mode(MockServerResponse::EchoHash);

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

    let temp_dir_path = std::env::temp_dir().join(format!(
        "rh_m18_{}",
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir_all(&temp_dir_path).expect("create temp dir");
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(&temp_dir_path, std::fs::Permissions::from_mode(0o700)).unwrap();
    let state_file = temp_dir_path.join("submitter_state.json");
    let kill_file = temp_dir_path.join("LIVE_STOP");
    let journal_path = temp_dir_path.join("presend_intent.bin");
    let events_path = temp_dir_path.join("events.jsonl");

    let clock = Arc::new(rh_ctl::clock::MockClock::new(1000));
    let state_flock = rh_ctl::flock::StateFlock::acquire(&state_file);
    let kill_checker = rh_ctl::kill_file::KillFileChecker::new(kill_file);
    let journal =
        Arc::new(rh_ctl::journal::PresendJournal::open(&journal_path).expect("open journal"));
    let events = Arc::new(rh_ctl::events::EventsLogger::open(&events_path).expect("open events"));
    let tracker = Arc::new(rh_ctl::OutcomeTracker::new());

    let gate_cfg = rh_ctl::GateConfig {
        mode: "live".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 100,
        max_head_age_ms: 300,
        initial_nonce: 16,
        executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        require_nonce_snapshot: true,
        nonce_ahead_grace_ns: 0,
        poller_stale_bound_ns: 0,
        poller_continuous_stale_halt_ns: 0,
    };

    let shutdown_flag = Arc::new(AtomicBool::new(false));
    let gate = Arc::new(
        rh_ctl::Gate::new(
            clock.clone(),
            gate_cfg,
            state_flock,
            kill_checker,
            journal,
            events,
            tracker,
        )
        .with_shutdown_flag(shutdown_flag.clone()),
    );

    let snapshot = Arc::new(rh_ctl::AtomicNonceSnapshot::new(
        16,
        0,
        clock.monotonic_now_ns(),
    ));
    gate.set_nonce_snapshot(snapshot);

    gate.grant_lease(&rh_ctl::types::GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-m18-01".to_string(),
        max_orders: 100_000,
        max_spend_wei: 10_000_000_000_000_000,
        max_gas_wei_per_order: 100_000_000_000_000,
        ttl_s: 3600,
        nonce_expected: 16,
    })
    .expect("grant initial lease");

    gate.process_heartbeat(&rh_ctl::types::Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000_000_000_000,
        lease_id: Some("lease-m18-01".to_string()),
        lease_ttl_refreshed: true,
    });

    let tx = sample_signed_tx("ord_m18_shutdown", 16);
    mock_server.register_tx(&tx.raw_bytes, &tx.tx_hash);
    let order = make_order(&tx);
    let mut permit = gate
        .check_and_reserve(&order)
        .expect("check_and_reserve failed");
    gate.commit_sent(&mut permit, tx.tx_hash.clone(), 1000)
        .expect("commit_sent failed");
    assert!(permit.is_committed());

    // After pre-write point: shutdown is requested on Gate
    shutdown_flag.store(true, Ordering::SeqCst);
    assert!(
        permit.shutdown_requested(),
        "permit must see shutdown requested"
    );

    let initial_req_count = mock_server.request_count();

    // send_raw must refuse at line 553 before writing to the socket
    let res = sender.send_raw(&tx, Some(&keys), &permit, true);
    match res {
        Err(SendError::Refused(reason)) => {
            assert!(
                reason.contains("shutdown requested before transaction write"),
                "unexpected refusal reason: {reason}"
            );
        }
        other => panic!("expected SendError::Refused, got {:?}", other),
    }

    // Assert that the write NEVER happened on the socket
    assert_eq!(
        mock_server.request_count(),
        initial_req_count,
        "write must not happen after shutdown is requested"
    );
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
