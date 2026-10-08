use clap::Parser;
use rh_engine::runner::RunArgs;
use rh_engine::sender_observation::{
    sanitize_observation, start_observation_runner, validate_output_path, ObservationConfig,
    ObservationError,
};
use rh_sender::{SendObservation, SendStage};
use std::fs::{self, File};
use std::io::Write;
use std::path::PathBuf;

#[derive(clap::Parser, Debug)]
struct TestCli {
    #[command(flatten)]
    args: RunArgs,
}

#[test]
fn test_cli_defaults_zero_side_effect() {
    let dummy_args = vec![
        "rh-engine",
        "--mode",
        "refuse",
        "--ctl-sock",
        "/tmp/ctl.sock",
        "--watchlist",
        "/tmp/wl.json",
        "--tax-cache",
        "/tmp/tax.json",
        "--pair-persistence",
        "/tmp/pp.json",
        "--rpc-url",
        "http://127.0.0.1:8545",
        "--state-dir",
        "/tmp/state",
    ];
    let parsed = TestCli::try_parse_from(dummy_args).expect("parse args should succeed");
    assert!(
        parsed.args.sender_observations_out.is_none(),
        "default sender_observations_out must be None"
    );
}

#[test]
fn test_cli_optin_flag_parsed() {
    let dummy_args = vec![
        "rh-engine",
        "--mode",
        "refuse",
        "--ctl-sock",
        "/tmp/ctl.sock",
        "--watchlist",
        "/tmp/wl.json",
        "--tax-cache",
        "/tmp/tax.json",
        "--pair-persistence",
        "/tmp/pp.json",
        "--rpc-url",
        "http://127.0.0.1:8545",
        "--state-dir",
        "/tmp/state",
        "--sender-observations-out",
        "/tmp/sender_obs.jsonl",
    ];
    let parsed = TestCli::try_parse_from(dummy_args).expect("parse args should succeed");
    assert_eq!(
        parsed.args.sender_observations_out,
        Some(PathBuf::from("/tmp/sender_obs.jsonl")),
        "optin path must be parsed correctly"
    );
}

#[test]
fn test_create_new_refuses_overwrite() {
    let temp_dir = tempfile::tempdir().expect("create tempdir");
    let target_file = temp_dir.path().join("existing_obs.jsonl");

    // Pre-create file with sentinel bytes
    {
        let mut f = File::create(&target_file).expect("pre-create file");
        f.write_all(b"EXISTING_DATA\n").expect("write sentinel");
    }

    let config = ObservationConfig::default();
    let res = start_observation_runner(&target_file, config);
    match res {
        Err(ObservationError::FileAlreadyExists) => {}
        Err(e) => panic!("expected FileAlreadyExists error, got other error: {}", e),
        Ok(_) => panic!("expected FileAlreadyExists error, but got Ok"),
    }

    // Verify existing file was not modified or overwritten
    let content = fs::read_to_string(&target_file).expect("read file");
    assert_eq!(content, "EXISTING_DATA\n");
}

#[test]
fn test_sanitization_strict_no_secret_leakage() {
    let fake_secret = "PRIVATE_KEY_0x123456789abcdef_SECRET_TOKEN";
    let fake_body = "{\"jsonrpc\":\"2.0\",\"error\":{\"message\":\"secret_auth_token_xyz\"}}";
    let fake_url = "https://user:password@sequencer.internal:8545/path?token=SECRET_123";

    let raw_obs = SendObservation {
        order_id: format!("order-1_{}", fake_secret),
        tx_hash: "0x11223344556677889900aabbccddeeff11223344556677889900aabbccddeeff".to_string(),
        request_id: 42,
        connection_slot: Some(1),
        connection_generation: Some(2),
        peer: Some(fake_url.to_string()),
        payload_len: 256,
        rpc_response_id: Some(101),
        response_tx_hash: Some(format!("0xbad_hash_{}", fake_secret)),
        stage: SendStage::WriteComplete,
        monotonic_ns: Some(1_700_000_000_000),
        clock_error: Some("os_syscall_failed".to_string()),
        result: Some(fake_body.to_string()),
    };

    let safe_rec = sanitize_observation(&raw_obs);

    // 1. Peer: invalid SocketAddr must be None, never leaking fake_url
    assert_eq!(safe_rec.peer, None, "untrusted url must not be emitted as peer");

    // 2. Response tx hash: invalid hex hash format must be None, never leaking fake_secret
    assert_eq!(
        safe_rec.response_tx_hash, None,
        "invalid tx_hash must be None"
    );

    // 3. Result class: containing secret/json punctuation must be sanitized
    assert_eq!(
        safe_rec.result_class.as_deref(),
        Some("sanitized_sensitive"),
        "body containing secret keywords/json punctuation must be classified as sanitized_sensitive"
    );

    // 4. Order ID: sanitized to valid chars and truncated
    assert!(
        safe_rec.order_id.is_some(),
        "sanitized order id should exist"
    );

    // 5. Serialize to JSON string and verify no secret string appears anywhere
    let json_str = serde_json::to_string(&safe_rec).expect("serialize");
    assert!(
        !json_str.contains("PRIVATE_KEY"),
        "secret leaked in JSON: {}",
        json_str
    );
    assert!(
        !json_str.contains("password"),
        "password leaked in JSON: {}",
        json_str
    );
    assert!(
        !json_str.contains("secret_auth_token"),
        "auth token leaked in JSON: {}",
        json_str
    );
    assert!(
        !json_str.contains("token=SECRET"),
        "query token leaked in JSON: {}",
        json_str
    );
}

#[test]
fn test_disallowed_output_directory() {
    let bad_paths = vec![
        PathBuf::from("/etc/bad_obs.jsonl"),
        PathBuf::from("/usr/bad_obs.jsonl"),
        PathBuf::from("/root/bad_obs.jsonl"),
        PathBuf::from("relative_disallowed.jsonl"),
    ];

    for path in bad_paths {
        let res = validate_output_path(&path, None);
        assert!(
            res.is_err(),
            "path {:?} should be rejected as disallowed",
            path
        );
    }
}

#[cfg(feature = "test-mock")]
mod mock_tests {
    use super::*;
    use rh_ctl::gate::CheckOrder;
    use rh_ctl::test_helpers::TestGateEnv;
    use rh_sender::mock_server::MockTlsServer;
    use rh_sender::{LiveKeys, Mode, SendObservationHandle, Sender, SenderConfig, SignedRawTx};
    use std::io::{BufRead, BufReader};
    use std::net::SocketAddr;
    use std::time::{Duration, Instant};

    fn setup_mock_sender(
        observer: std::sync::Arc<rh_sender::SendObserver>,
    ) -> (MockTlsServer, Sender, LiveKeys) {
        let mock_server = MockTlsServer::start();
        let port = mock_server.addr().port();
        let client_tls = mock_server.client_config();
        let addr: SocketAddr = format!("127.0.0.1:{}", port).parse().unwrap();

        let cfg = SenderConfig {
            mode: Mode::Live,
            host: "127.0.0.1".to_string(),
            port,
            enable_keep_alive_pinger: false,
        };

        let keys = LiveKeys::new_test_token();
        let sender = Sender::new_test_mock(cfg, addr, client_tls, Some(keys.clone()))
            .expect("create test mock sender")
            .with_observer(observer);
        (mock_server, sender, keys)
    }

    fn send_test_order(
        sender: &mut Sender,
        mock_server: &MockTlsServer,
        keys: &LiveKeys,
        nonce: u64,
        order_id: &str,
    ) {
        let raw = vec![0x02, 0xf8, 0x64, (nonce & 0xff) as u8, 0x02];
        let tx_hash = format!("0x{:0>64x}", nonce + 100);
        let tx = SignedRawTx {
            order_id: order_id.to_string(),
            tx_hash: tx_hash.clone(),
            nonce,
            raw_bytes: raw.clone(),
            timestamp_max: None,
        };
        mock_server.register_tx(&raw, &tx.tx_hash);

        let order = CheckOrder {
            order_id: tx.order_id.clone(),
            quote_block: 1,
            head_block: 1,
            now_unix: 1.0,
            nonce: tx.nonce,
            worst_case_wei: 1,
        };

        let gate_env = TestGateEnv::new(0);
        let permit = gate_env.issue_committed_permit(&order, &tx.tx_hash);
        let _ = sender.send_raw(&tx, Some(keys), &permit, true);
    }

    #[test]
    fn test_loopback_mock_end_to_end_observations() {
        let temp_dir = tempfile::tempdir().expect("create tempdir");
        let target_file = temp_dir.path().join("e2e_mock_obs.jsonl");

        let (observer, mut runner) =
            start_observation_runner(&target_file, ObservationConfig::default())
                .expect("start runner");

        let (mock_server, mut sender, keys) = setup_mock_sender(observer);
        send_test_order(&mut sender, &mock_server, &keys, 1, "obs-e2e-order-1");

        // Wait and drain observations
        let summary = runner.stop_and_drain(Duration::from_millis(1000));
        assert!(
            summary.total_written >= 3,
            "expected multiple observations emitted across stages, got {}",
            summary.total_written
        );

        // Read back JSONL and verify preserved fields
        let file = File::open(&target_file).expect("open observation file");
        let reader = BufReader::new(file);
        let mut stages_seen = Vec::new();

        for line in reader.lines() {
            let line = line.expect("read line");
            let v: serde_json::Value = serde_json::from_str(&line).expect("parse json");
            let stage = v["stage"].as_str().expect("stage must be string").to_string();
            stages_seen.push(stage);

            if let Some(oid) = v.get("order_id").and_then(|o| o.as_str()) {
                assert_eq!(oid, "obs-e2e-order-1");
            }
            if let Some(m) = v.get("monotonic_ns") {
                assert!(m.is_number(), "monotonic_ns must be a number");
            }
        }

        assert!(
            stages_seen.contains(&"request_start".to_string()),
            "stages seen {:?} must contain request_start",
            stages_seen
        );
        assert!(
            stages_seen.contains(&"write_complete".to_string()),
            "stages seen {:?} must contain write_complete",
            stages_seen
        );
    }

    #[test]
    fn test_byte_cap_and_record_cap_enforced() {
        let temp_dir = tempfile::tempdir().expect("create tempdir");
        let target_file = temp_dir.path().join("capped_obs.jsonl");

        let small_cap_bytes = 400; // Only allows ~2 records
        let config = ObservationConfig {
            queue_capacity: 64,
            max_bytes: small_cap_bytes,
            max_records: 100,
            allowed_directories: None,
        };

        let (observer, mut runner) =
            start_observation_runner(&target_file, config).expect("start runner");

        let (mock_server, mut sender, keys) = setup_mock_sender(observer);

        // Send 10 orders (generating ~30-50 stage events)
        for i in 1..=10 {
            send_test_order(&mut sender, &mock_server, &keys, i, &format!("cap-order-{}", i));
        }

        let summary = runner.stop_and_drain(Duration::from_millis(1000));

        assert!(
            summary.cap_exceeded,
            "cap_exceeded must be true when max_bytes reached"
        );
        assert!(
            summary.cap_dropped > 0,
            "cap_dropped must be > 0 (got {})",
            summary.cap_dropped
        );
        assert!(
            summary.bytes_written <= small_cap_bytes,
            "bytes_written ({}) must not exceed max_bytes ({})",
            summary.bytes_written,
            small_cap_bytes
        );

        let metadata = fs::metadata(&target_file).expect("file metadata");
        assert!(
            metadata.len() <= small_cap_bytes,
            "disk file size ({}) must not exceed max_bytes ({})",
            metadata.len(),
            small_cap_bytes
        );
    }

    #[test]
    fn test_slow_consumer_backpressure_and_queue_drop_observable() {
        // Construct with capacity = 1
        let (observer, handle) = SendObservationHandle::new(1);
        let (mock_server, mut sender, keys) = setup_mock_sender(observer);

        // Flood 10 orders through sender
        for i in 1..=10 {
            send_test_order(&mut sender, &mock_server, &keys, i, &format!("flood-order-{}", i));
        }

        let dropped = handle.dropped_count();
        assert!(
            dropped > 0,
            "dropped_count must observe queue overflows without blocking producer (got {})",
            dropped
        );
    }

    #[test]
    fn test_bounded_shutdown_no_hung() {
        let temp_dir = tempfile::tempdir().expect("create tempdir");
        let target_file = temp_dir.path().join("shutdown_obs.jsonl");

        let (observer, mut runner) =
            start_observation_runner(&target_file, ObservationConfig::default())
                .expect("start runner");

        let (mock_server, mut sender, keys) = setup_mock_sender(observer);
        for i in 1..=5 {
            send_test_order(&mut sender, &mock_server, &keys, i, &format!("term-order-{}", i));
        }

        let start = Instant::now();
        let summary = runner.stop_and_drain(Duration::from_millis(500));
        let elapsed = start.elapsed();

        assert!(
            elapsed < Duration::from_millis(500),
            "stop_and_drain must complete within bounded timeout (took {:?})",
            elapsed
        );
        assert!(
            summary.total_written > 0,
            "total_written must be > 0 (got {})",
            summary.total_written
        );
    }

    #[test]
    fn test_production_wiring_attach_only_optin() {
        let (observer, handle) = SendObservationHandle::new(16);
        let mock_server = MockTlsServer::start();
        let port = mock_server.addr().port();
        let client_tls = mock_server.client_config();
        let addr: SocketAddr = format!("127.0.0.1:{}", port).parse().unwrap();
        let cfg = SenderConfig {
            mode: Mode::Live,
            host: "127.0.0.1".to_string(),
            port,
            enable_keep_alive_pinger: false,
        };
        let keys = LiveKeys::new_test_token();

        // 1. Without with_observer (default off)
        let mut sender_unobserved = Sender::new_test_mock(
            cfg.clone(),
            addr,
            client_tls.clone(),
            Some(keys.clone()),
        )
        .expect("create unobserved sender");
        send_test_order(&mut sender_unobserved, &mock_server, &keys, 1, "order-unobserved");
        assert!(
            handle.try_recv().is_err(),
            "unobserved sender must emit zero events to the handle"
        );

        // 2. With with_observer (opt-in)
        let mut sender_observed = Sender::new_test_mock(cfg, addr, client_tls, Some(keys.clone()))
            .expect("create observed sender")
            .with_observer(observer);
        send_test_order(&mut sender_observed, &mock_server, &keys, 2, "order-observed");
        assert!(
            handle.try_recv().is_ok(),
            "observed sender must emit events to the handle"
        );
    }
}
