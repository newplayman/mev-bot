use clap::Parser;
use rh_engine::runner::RunArgs;
use rh_engine::sender_observation::{
    sanitize_observation, start_observation_runner, validate_output_path, ObservationConfig,
    ObservationError,
};
use rh_sender::{SendObservation, SendStage};
use std::fs::{self, File};
use std::io::Write;
use std::path::{Path, PathBuf};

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
        "/data/sender_obs.jsonl",
    ];
    let parsed = TestCli::try_parse_from(dummy_args).expect("parse args should succeed");
    assert_eq!(
        parsed.args.sender_observations_out,
        Some(PathBuf::from("/data/sender_obs.jsonl")),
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

    let config = ObservationConfig {
        allowed_directories: Some(vec![temp_dir.path().to_path_buf()]),
        ..Default::default()
    };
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
fn test_validate_output_path_strict_production_and_escapes() {
    let temp_dir = tempfile::tempdir().expect("create tempdir");

    // 1. Production default (allowed_directories: None) must reject non-/data paths
    let tmp_path = temp_dir.path().join("prod_attempt.jsonl");
    let res_prod = validate_output_path(&tmp_path, None);
    assert!(
        res_prod.is_err(),
        "production default must reject temporary directories: {:?}",
        tmp_path
    );

    // 2. Reject relative paths
    let rel_path = Path::new("relative_obs.jsonl");
    assert!(
        validate_output_path(rel_path, None).is_err(),
        "relative path must be rejected"
    );

    // 3. Reject paths containing ".." components
    let traversal_path = temp_dir.path().join("../escape.jsonl");
    assert!(
        validate_output_path(&traversal_path, Some(&[temp_dir.path().to_path_buf()])).is_err(),
        "path containing '..' traversal component must be rejected"
    );

    // 4. Reject sensitive system directories
    let sys_paths = [
        PathBuf::from("/etc/forbidden.jsonl"),
        PathBuf::from("/usr/forbidden.jsonl"),
        PathBuf::from("/root/forbidden.jsonl"),
        PathBuf::from("/bin/forbidden.jsonl"),
    ];
    for p in &sys_paths {
        assert!(
            validate_output_path(p, None).is_err(),
            "sensitive system path {:?} must be rejected",
            p
        );
    }

    // 5. Explicitly test parent symlink escape rejection
    #[cfg(unix)]
    {
        use std::os::unix::fs::symlink;
        let outside_dir = tempfile::tempdir().expect("outside tempdir");
        let symlink_parent = temp_dir.path().join("symlink_parent");
        // Create a symlink pointing outside the allowed root
        if symlink(outside_dir.path(), &symlink_parent).is_ok() {
            let target_via_symlink = symlink_parent.join("obs.jsonl");
            let res =
                validate_output_path(&target_via_symlink, Some(&[temp_dir.path().to_path_buf()]));
            assert!(
                res.is_err(),
                "symlink pointing outside allowed root must be rejected by canonicalize"
            );
        }
    }
}

#[test]
fn test_sanitization_strict_no_secret_leakage_and_anti_reflection() {
    let fake_secret = "SUPER_SECRET_ALPHANUMERIC_KEY_ABC123";
    let fake_body = "{\"jsonrpc\":\"2.0\",\"raw_body\":\"secret_auth_token_xyz\"}";
    let fake_url = "https://user:password@sequencer.internal:8545/path?api_key=SECRET_TOKEN_9999";
    let illegal_short_hash = "0xdeadbeef";
    let valid_full_hash = "0x11223344556677889900aabbccddeeff11223344556677889900aabbccddeeff";

    let raw_obs = SendObservation {
        order_id: format!("order_{}_{}", fake_secret, "key=xyz"),
        tx_hash: illegal_short_hash.to_string(),
        request_id: 42,
        connection_slot: Some(1),
        connection_generation: Some(2),
        peer: Some(fake_url.to_string()),
        payload_len: 256,
        rpc_response_id: Some(101),
        response_tx_hash: Some(valid_full_hash.to_string()),
        stage: SendStage::WriteComplete,
        monotonic_ns: Some(1_700_000_000_000),
        clock_error: Some("os_syscall_failed".to_string()),
        result: Some(fake_body.to_string()),
    };

    let safe_rec = sanitize_observation(&raw_obs);

    // 1. Peer: invalid SocketAddr must be None, never reflecting fake_url or query keys
    assert_eq!(
        safe_rec.peer, None,
        "untrusted url must not be emitted as peer"
    );

    // 2. tx_hash: "0xdeadbeef" (only 10 chars, not 66) must be None
    assert_eq!(
        safe_rec.tx_hash, None,
        "illegal short hash '0xdeadbeef' must be rejected"
    );

    // 3. response_tx_hash: valid 66-character hash is preserved
    assert_eq!(
        safe_rec.response_tx_hash.as_deref(),
        Some(valid_full_hash),
        "valid 66-character tx_hash should be retained in lowercase"
    );

    // 4. Result class: arbitrary raw_body/secret mapped strictly to closed category "other"
    assert_eq!(
        safe_rec.result_class.as_deref(),
        Some("other"),
        "free-form JSON/secret text must be strictly mapped to closed category"
    );

    // 5. Order ID: strictly output as deterministic SHA-256 digest `ord_sha256:<hex16>`
    let oid = safe_rec
        .order_id
        .as_deref()
        .expect("sanitized order_id must exist");
    assert!(
        oid.starts_with("ord_sha256:"),
        "order_id must be formatted as ord_sha256 digest, got: {}",
        oid
    );
    assert_eq!(
        oid.len(),
        11 + 16,
        "ord_sha256 must have exactly 16 hex characters suffix"
    );

    // 6. Serialize to JSON string and verify NO secret substring or rawbody substring is reflected
    let json_str = serde_json::to_string(&safe_rec).expect("serialize");
    assert!(
        !json_str.contains("SUPER_SECRET"),
        "secret alphanumeric string leaked in JSON: {}",
        json_str
    );
    assert!(
        !json_str.contains("SECRET_TOKEN_9999"),
        "URL query key leaked in JSON: {}",
        json_str
    );
    assert!(
        !json_str.contains("raw_body"),
        "JSON raw_body leaked in JSON: {}",
        json_str
    );
    assert!(
        !json_str.contains("0xdeadbeef"),
        "illegal hash 0xdeadbeef leaked in JSON: {}",
        json_str
    );
    assert!(
        !json_str.contains("password"),
        "password leaked in JSON: {}",
        json_str
    );
}

#[cfg(feature = "test-mock")]
mod mock_tests {
    use super::*;
    use rh_ctl::gate::CheckOrder;
    use rh_ctl::test_helpers::TestGateEnv;
    use rh_engine::sender_observation::ObservationRunner;
    use rh_sender::mock_server::MockTlsServer;
    use rh_sender::{LiveKeys, Mode, SendObservationHandle, Sender, SenderConfig, SignedRawTx};
    use std::io::{self, BufRead, BufReader};
    use std::net::SocketAddr;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::Arc;
    use std::thread;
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

    struct ControllableBlockingWriter {
        block_gate: Arc<AtomicBool>,
        bytes_written: Arc<AtomicBool>,
    }

    impl io::Write for ControllableBlockingWriter {
        fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
            self.bytes_written.store(true, Ordering::Release);
            while self.block_gate.load(Ordering::Acquire) {
                thread::sleep(Duration::from_millis(5));
            }
            Ok(buf.len())
        }

        fn flush(&mut self) -> io::Result<()> {
            while self.block_gate.load(Ordering::Acquire) {
                thread::sleep(Duration::from_millis(5));
            }
            Ok(())
        }
    }

    struct WriteAndFlushFailWriter;

    impl io::Write for WriteAndFlushFailWriter {
        fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
            let _ = buf;
            Err(io::Error::other("write failed"))
        }

        fn flush(&mut self) -> io::Result<()> {
            Err(io::Error::other("flush failed"))
        }
    }

    #[test]
    fn test_blocking_writer_timeout_returns_incomplete_within_ms_threshold() {
        let block_gate = Arc::new(AtomicBool::new(true)); // Initially blocking
        let bytes_written = Arc::new(AtomicBool::new(false));

        let writer = ControllableBlockingWriter {
            block_gate: block_gate.clone(),
            bytes_written: bytes_written.clone(),
        };

        let (observer, handle) = SendObservationHandle::new(16);
        let mut runner =
            ObservationRunner::start_with_writer(handle, writer, ObservationConfig::default());

        let (mock_server, mut sender, keys) = setup_mock_sender(observer);
        send_test_order(&mut sender, &mock_server, &keys, 999, "block-test-ord");

        // Wait until consumer hits the blocking writer
        let spin_start = Instant::now();
        while !bytes_written.load(Ordering::Acquire)
            && spin_start.elapsed() < Duration::from_millis(1000)
        {
            thread::sleep(Duration::from_millis(5));
        }
        assert!(
            bytes_written.load(Ordering::Acquire),
            "blocked-writer negative case must reach Write::write before stop is tested"
        );

        // Call stop_and_drain with 50ms timeout
        let timeout = Duration::from_millis(50);
        let start = Instant::now();
        let summary = runner.stop_and_drain(timeout);
        let elapsed = start.elapsed();

        // 1. Must return boundedly within ms threshold (never hang)
        assert!(
            elapsed < Duration::from_millis(250),
            "stop_and_drain must return boundedly under blocked writer, took {:?}",
            elapsed
        );

        // 2. Summary must report incomplete and timed_out
        assert!(
            summary.timed_out,
            "summary must flag timed_out = true under blocked writer"
        );
        assert!(
            !summary.is_complete,
            "summary must flag is_complete = false when timeout occurs"
        );
        assert!(
            summary.residual_count_unknown,
            "timeout does not reveal remaining queue length"
        );
        assert!(
            summary.worker_counters_unknown,
            "detached worker cannot return final counters"
        );
        assert!(
            !summary.producer_quiesced,
            "sender producer remains outside this consumer stop"
        );

        // Release blocking gate to allow worker to exit cleanly
        block_gate.store(false, Ordering::Release);
    }

    #[test]
    fn test_disconnected_consumer_write_and_flush_errors_mark_incomplete() {
        let (observer, handle) = SendObservationHandle::new(8);
        let mut runner = ObservationRunner::start_with_writer(
            handle,
            WriteAndFlushFailWriter,
            ObservationConfig::default(),
        );
        observer.emit_test_observation(SendObservation {
            order_id: "write-failure-test".to_string(),
            tx_hash: String::new(),
            request_id: 1,
            connection_slot: None,
            connection_generation: None,
            peer: None,
            payload_len: 0,
            rpc_response_id: None,
            response_tx_hash: None,
            stage: SendStage::RequestStart,
            monotonic_ns: Some(1),
            clock_error: None,
            result: None,
        });
        drop(observer); // Close the actual producer side, exercising the consumer's disconnected path.

        let summary = runner.stop_and_drain(Duration::from_millis(500));
        assert_eq!(summary.total_received, 1);
        assert_eq!(
            summary.write_errors, 2,
            "write and flush failures must both be counted"
        );
        assert!(
            !summary.is_complete,
            "writer failures must invalidate window completeness"
        );
        assert!(
            summary.producer_quiesced,
            "disconnected channel proves producer quiescence"
        );
    }

    #[test]
    fn test_repeated_stop_preserves_real_consumer_residual_incompleteness() {
        let block_gate = Arc::new(AtomicBool::new(true));
        let bytes_written = Arc::new(AtomicBool::new(false));
        let writer = ControllableBlockingWriter {
            block_gate: block_gate.clone(),
            bytes_written: bytes_written.clone(),
        };
        let (observer, handle) = SendObservationHandle::new(8_192);
        let mut runner =
            ObservationRunner::start_with_writer(handle, writer, ObservationConfig::default());
        // Inject through the real bounded queue; only event production is synthetic.
        // The consumer and stop/drain implementation below are the production code.
        for i in 0..5_000 {
            observer.emit_test_observation(SendObservation {
                order_id: format!("residual-{i}"),
                tx_hash: String::new(),
                request_id: i,
                connection_slot: None,
                connection_generation: None,
                peer: None,
                payload_len: 0,
                rpc_response_id: None,
                response_tx_hash: None,
                stage: SendStage::RequestStart,
                monotonic_ns: Some(i),
                clock_error: None,
                result: None,
            });
        }
        let spin_start = Instant::now();
        while !bytes_written.load(Ordering::Acquire)
            && spin_start.elapsed() < Duration::from_secs(2)
        {
            thread::sleep(Duration::from_millis(5));
        }
        assert!(
            bytes_written.load(Ordering::Acquire),
            "consumer must enter blocked write"
        );

        let release_gate = block_gate.clone();
        let release_thread = thread::spawn(move || {
            thread::sleep(Duration::from_millis(20));
            release_gate.store(false, Ordering::Release);
        });
        let first = runner.stop_and_drain(Duration::from_secs(2));
        release_thread.join().expect("release writer gate");
        assert!(
            first.residual_events_observed > 0,
            "real consumer must observe residual queue entries"
        );
        assert!(
            first.residual_count_unknown,
            "only one bounded probe is counted; remaining residual count is unknown"
        );
        assert!(
            !first.producer_quiesced,
            "consumer stop does not quiesce a still-owned producer"
        );
        assert!(
            !first.is_complete,
            "residual queue must make the closed window incomplete"
        );

        let second = runner.stop_and_drain(Duration::from_secs(2));
        assert_eq!(
            second.residual_events_observed,
            first.residual_events_observed
        );
        assert!(second.residual_count_unknown);
        assert!(
            !second.is_complete,
            "a repeated stop must preserve residual incompleteness"
        );
    }

    #[test]
    fn test_loopback_mock_end_to_end_observations() {
        let temp_dir = tempfile::tempdir().expect("create tempdir");
        let target_file = temp_dir.path().join("e2e_mock_obs.jsonl");

        let config = ObservationConfig {
            allowed_directories: Some(vec![temp_dir.path().to_path_buf()]),
            ..Default::default()
        };

        let (observer, mut runner) =
            start_observation_runner(&target_file, config).expect("start runner");

        let (mock_server, mut sender, keys) = setup_mock_sender(observer);
        send_test_order(&mut sender, &mock_server, &keys, 1, "obs-e2e-order-1");

        // Wait and drain observations
        let summary = runner.stop_and_drain(Duration::from_millis(1000));
        assert!(
            summary.total_written >= 3,
            "expected multiple observations emitted across stages, got {}",
            summary.total_written
        );
        assert!(
            summary.is_complete,
            "summary must be complete for clean run"
        );
        assert!(!summary.timed_out, "timed_out must be false");

        // Read back JSONL and verify preserved fields
        let file = File::open(&target_file).expect("open observation file");
        let reader = BufReader::new(file);
        let mut stages_seen = Vec::new();

        for line in reader.lines() {
            let line = line.expect("read line");
            let v: serde_json::Value = serde_json::from_str(&line).expect("parse json");
            let stage = v["stage"]
                .as_str()
                .expect("stage must be string")
                .to_string();
            stages_seen.push(stage);

            if let Some(oid) = v.get("order_id").and_then(|o| o.as_str()) {
                assert!(
                    oid.starts_with("ord_sha256:"),
                    "order_id must be ord_sha256 format"
                );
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
            allowed_directories: Some(vec![temp_dir.path().to_path_buf()]),
        };

        let (observer, mut runner) =
            start_observation_runner(&target_file, config).expect("start runner");

        let (mock_server, mut sender, keys) = setup_mock_sender(observer);

        // Send 10 orders (generating ~30-50 stage events)
        for i in 1..=10 {
            send_test_order(
                &mut sender,
                &mock_server,
                &keys,
                i,
                &format!("cap-order-{}", i),
            );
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
            !summary.is_complete,
            "summary.is_complete must be false when cap exceeded"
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
            send_test_order(
                &mut sender,
                &mock_server,
                &keys,
                i,
                &format!("flood-order-{}", i),
            );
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

        let config = ObservationConfig {
            allowed_directories: Some(vec![temp_dir.path().to_path_buf()]),
            ..Default::default()
        };

        let (observer, mut runner) =
            start_observation_runner(&target_file, config).expect("start runner");

        let (mock_server, mut sender, keys) = setup_mock_sender(observer);
        for i in 1..=5 {
            send_test_order(
                &mut sender,
                &mock_server,
                &keys,
                i,
                &format!("term-order-{}", i),
            );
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
        assert!(
            !summary.timed_out,
            "timed_out must be false for normal clean shutdown"
        );
        assert!(
            summary.is_complete,
            "is_complete must be true for clean drain"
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
        let mut sender_unobserved =
            Sender::new_test_mock(cfg.clone(), addr, client_tls.clone(), Some(keys.clone()))
                .expect("create unobserved sender");
        send_test_order(
            &mut sender_unobserved,
            &mock_server,
            &keys,
            1,
            "order-unobserved",
        );
        assert!(
            handle.try_recv().is_err(),
            "unobserved sender must emit zero events to the handle"
        );

        // 2. With with_observer (opt-in)
        let mut sender_observed = Sender::new_test_mock(cfg, addr, client_tls, Some(keys.clone()))
            .expect("create observed sender")
            .with_observer(observer);
        send_test_order(
            &mut sender_observed,
            &mock_server,
            &keys,
            2,
            "order-observed",
        );
        assert!(
            handle.try_recv().is_ok(),
            "observed sender must emit events to the handle"
        );
    }
}

mod diagnostic_formatter_tests {
    use rh_engine::ObservationSummary;
    use std::collections::{BTreeMap, BTreeSet};

    const ALLOWED_FIELDS: &[&str] = &[
        "received",
        "written",
        "bytes",
        "queue_dropped",
        "cap_dropped",
        "write_errors",
        "cap_exceeded",
        "timed_out",
        "complete",
        "producer_quiesced",
        "residual_events_observed",
        "residual_count_unknown",
        "worker_counters_unknown",
        "scope",
    ];

    fn parse_runner_summary(line: &str) -> BTreeMap<String, String> {
        let prefix = "SENDER_OBSERVATION_RUNNER_SUMMARY ";
        assert!(
            line.starts_with(prefix),
            "Diagnostic line must start with prefix '{}', got: {}",
            prefix,
            line
        );
        let payload = &line[prefix.len()..];
        let mut fields = BTreeMap::new();
        for token in payload.split_whitespace() {
            let parts: Vec<&str> = token.splitn(2, '=').collect();
            assert_eq!(parts.len(), 2, "Token must be key=value, got: {}", token);
            let prev = fields.insert(parts[0].to_string(), parts[1].to_string());
            assert!(
                prev.is_none(),
                "Duplicate key '{}' in diagnostic line",
                parts[0]
            );
        }
        fields
    }

    fn assert_strict_schema(fields: &BTreeMap<String, String>) {
        // 1. Strict whitelist check: no arbitrary or sensitive fields emitted
        let mut expected_set = BTreeSet::new();
        for field in ALLOWED_FIELDS {
            expected_set.insert(field.to_string());
        }
        let actual_set: BTreeSet<String> = fields.keys().cloned().collect();
        assert_eq!(
            actual_set, expected_set,
            "Fields emitted must strictly match allowed diagnostic schema"
        );

        // 2. Closed scope requirement
        assert_eq!(
            fields.get("scope").map(|s| s.as_str()),
            Some("consumer_window"),
            "Diagnostic scope must explicitly be consumer_window"
        );

        // 3. Sensitive content leak check: ensure no URL, key, secret, payload, or path leaks
        for (k, v) in fields {
            for forbidden in &["http", "key", "secret", "ord_", "0x", "/"] {
                assert!(
                    !k.contains(forbidden) && !v.contains(forbidden),
                    "Diagnostic output must not leak URLs, keys, secrets, payloads, orders, or paths: {}={}",
                    k, v
                );
            }
        }
    }

    #[test]
    fn test_formatter_normal_window_cannot_infer_finality() {
        let summary = ObservationSummary {
            total_received: 100,
            total_written: 100,
            bytes_written: 4096,
            is_complete: true,
            producer_quiesced: false,
            timed_out: false,
            residual_events_observed: 0,
            residual_count_unknown: false,
            worker_counters_unknown: false,
            ..Default::default()
        };

        let line = summary.format_runner_summary();
        let fields = parse_runner_summary(&line);
        assert_strict_schema(&fields);

        assert_eq!(fields.get("received").unwrap(), "100");
        assert_eq!(fields.get("written").unwrap(), "100");
        assert_eq!(fields.get("bytes").unwrap(), "4096");
        assert_eq!(fields.get("complete").unwrap(), "true");
        assert_eq!(fields.get("producer_quiesced").unwrap(), "false");
        assert_eq!(fields.get("timed_out").unwrap(), "false");
        assert_eq!(fields.get("residual_count_unknown").unwrap(), "false");
        assert_eq!(fields.get("worker_counters_unknown").unwrap(), "false");
        assert_eq!(fields.get("scope").unwrap(), "consumer_window");

        // Semantic assertion: complete=true when producer_quiesced=false strictly does not infer session finality
        assert!(
            fields.get("complete").unwrap() == "true"
                && fields.get("producer_quiesced").unwrap() == "false",
            "Window complete does not imply session finality when producer_quiesced is false"
        );
    }

    #[test]
    fn test_formatter_timeout_unknown_counters_incomplete() {
        let mut summary = ObservationSummary {
            total_received: 10,
            total_written: 0, // Detached before collecting counters
            timed_out: true,
            worker_counters_unknown: true,
            residual_count_unknown: true,
            producer_quiesced: false,
            ..Default::default()
        };
        summary.finalize_completeness(true, false);

        let line = rh_engine::format_observation_summary(&summary);
        let fields = parse_runner_summary(&line);
        assert_strict_schema(&fields);

        assert_eq!(fields.get("timed_out").unwrap(), "true");
        assert_eq!(fields.get("worker_counters_unknown").unwrap(), "true");
        assert_eq!(fields.get("residual_count_unknown").unwrap(), "true");
        assert_eq!(fields.get("complete").unwrap(), "false");
        // Clarify zero misconception: total_written=0 is not confirmed zero writes when worker_counters_unknown is true
        assert_eq!(fields.get("written").unwrap(), "0");
    }

    #[test]
    fn test_formatter_residual_unknown_incomplete() {
        let mut summary = ObservationSummary {
            total_received: 50,
            total_written: 50,
            residual_events_observed: 8,
            residual_count_unknown: true,
            producer_quiesced: false,
            ..Default::default()
        };
        summary.finalize_completeness(false, true);

        let line = summary.format_runner_summary();
        let fields = parse_runner_summary(&line);
        assert_strict_schema(&fields);

        assert_eq!(fields.get("residual_events_observed").unwrap(), "8");
        assert_eq!(fields.get("residual_count_unknown").unwrap(), "true");
        assert_eq!(fields.get("complete").unwrap(), "false");
    }

    #[test]
    fn test_formatter_write_error_negative() {
        let mut summary = ObservationSummary {
            total_received: 20,
            total_written: 15,
            write_errors: 5,
            ..Default::default()
        };
        summary.finalize_completeness(false, false);

        let line = summary.format_runner_summary();
        let fields = parse_runner_summary(&line);
        assert_strict_schema(&fields);

        assert_eq!(fields.get("write_errors").unwrap(), "5");
        assert_eq!(fields.get("complete").unwrap(), "false");
    }

    #[test]
    fn test_formatter_helper_function_parity() {
        let summary = ObservationSummary {
            total_received: 12,
            total_written: 12,
            bytes_written: 500,
            queue_dropped: 1,
            cap_dropped: 2,
            write_errors: 0,
            cap_exceeded: false,
            timed_out: false,
            producer_quiesced: true,
            residual_events_observed: 0,
            residual_count_unknown: false,
            worker_counters_unknown: false,
            is_complete: false,
        };
        let method_output = summary.format_runner_summary();
        let helper_output = rh_engine::format_observation_summary(&summary);
        assert_eq!(method_output, helper_output);
    }
}
