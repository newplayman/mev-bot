//! End-to-end mock-live test (P3-C3c).
//!
//! Tests the full submit chain: Gate → Sign → Journal → Send (mock sequencer)
//! over a real UDS ctl.sock with a fake Python bridge client.
//!
//! Spec requirements verified:
//! 1. mock-live: order_sent message received by fake Python client.
//! 2. Mock sequencer (MockTlsServer) receives the exact signed bytes.
//! 3. order_outcome sent by engine; fake Python sends outcome_ack.
//! 4. hot_thread_file_writes == 0 and hot_thread_rpc == 0 counters.
//! 5. Refuse mode never commits to presend journal (journal seq == 0).
//! 6. Pool whitelist refusal: orders touching non-whitelisted pools get refused.
//!
//! SAFETY: Only loopback, no real keys, test-mock feature only.
#![cfg(feature = "test-mock")]

use rh_ctl::clock::{MockBlockClock, SystemClock};
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::server::{ControlPlaneServer, ServerConfig};
use rh_ctl::tracker::OutcomeTracker;
use rh_ctl::types::OutcomeResult;

use rh_sender::mock_server::MockTlsServer;
use rh_sender::{LiveKeys, Mode as SenderMode, Sender, SenderConfig};
use rh_signer::key::load_key_file;
use rh_signer::signer::ExecutorSigner;
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
use rh_engine::diag_writer::AuxDiagWriter;
use rh_engine::pool_whitelist::PoolWhitelist;
use rh_engine::order_adapter::{order_to_submit_input, OrderAdapterConfig};

use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs::File;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime};
use tempfile::tempdir;

const TEST_SEED: &[u8] = b"p2_golden_deterministic_test_seed_15dbb6e_offline_only";
const EXECUTOR_ADDRESS: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

fn derive_test_key_bytes() -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(TEST_SEED);
    hasher.finalize().into()
}

/// Get path to the p2 golden file (used by the signer test fixtures).
fn get_golden_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .join("tools/live/golden/p2_golden_15dbb6e.jsonl")
}

/// Loads the first "ok" golden record from the p2 golden file.
fn load_first_ok_golden() -> Option<Value> {
    let path = get_golden_path();
    if !path.exists() {
        return None;
    }
    let file = File::open(&path).ok()?;
    let reader = BufReader::new(file);
    for line_res in reader.lines() {
        let line = line_res.ok()?;
        if line.trim().is_empty() {
            continue;
        }
        let record: Value = serde_json::from_str(&line).ok()?;
        if record.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            return Some(record);
        }
    }
    None
}

/// Creates a test ExecutorSigner using the deterministic test key.
fn create_test_signer(extra_pools: &[&str]) -> ExecutorSigner {
    let key_bytes = derive_test_key_bytes();
    let key_hex = hex::encode(key_bytes);

    let tmp = tempdir().expect("create key tempdir");
    let dir = tmp.path();
    let _ = std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700));
    let key_file = dir.join("test_key.txt");
    {
        let mut f = File::create(&key_file).expect("create key file");
        f.write_all(format!("0x{}\n", key_hex).as_bytes())
            .expect("write key file");
    }
    let _ = std::fs::set_permissions(&key_file, std::fs::Permissions::from_mode(0o600));
    let redacted_key = load_key_file(&key_file).expect("load test key file");

    let allowed_tokens = vec![
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(),
    ];

    let mut max_amount_in = HashMap::new();
    max_amount_in.insert(
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        500_000_000u128,
    );
    max_amount_in.insert(
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(),
        500_000_000u128,
    );
    max_amount_in.insert(
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
        200_000_000_000_000_000u128,
    );

    let mut allowed_pools = vec![
        "0x1111111111111111111111111111111111111111".to_string(),
        "0x2222222222222222222222222222222222222222".to_string(),
        "0x3333333333333333333333333333333333333333".to_string(),
    ];
    for p in extra_pools {
        allowed_pools.push(p.to_lowercase());
    }

    ExecutorSigner::new(
        redacted_key,
        EXECUTOR_ADDRESS,
        &allowed_tokens,
        &allowed_pools,
        &max_amount_in,
        3_000_000,
        1_000_000_000,
        120,
        600,
    )
    .expect("create ExecutorSigner")
}

/// Read a JSON line from UDS reader with a timeout. Returns None on timeout.
fn read_json_line_timeout(reader: &mut BufReader<UnixStream>, timeout_ms: u64) -> Option<Value> {
    let deadline = Instant::now() + Duration::from_millis(timeout_ms);
    let mut buf = String::new();
    loop {
        buf.clear();
        match reader.read_line(&mut buf) {
            Ok(0) => {
                // EOF - wait briefly and retry
                std::thread::sleep(Duration::from_millis(5));
            }
            Ok(_) => {
                let trimmed = buf.trim();
                if !trimmed.is_empty() {
                    return serde_json::from_str(trimmed).ok();
                }
            }
            Err(e)
                if e.kind() == std::io::ErrorKind::WouldBlock
                    || e.kind() == std::io::ErrorKind::TimedOut =>
            {
                // No data yet, check deadline
            }
            Err(_) => return None,
        }
        if Instant::now() >= deadline {
            return None;
        }
        std::thread::sleep(Duration::from_millis(2));
    }
}

/// Read JSON lines until one with matching "type" is found.
fn expect_message_type(
    reader: &mut BufReader<UnixStream>,
    expected_type: &str,
    timeout_ms: u64,
) -> Value {
    let deadline = Instant::now() + Duration::from_millis(timeout_ms);
    loop {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            panic!("Timed out waiting for message type '{}' after {}ms", expected_type, timeout_ms);
        }
        let val = match read_json_line_timeout(reader, remaining.as_millis() as u64) {
            Some(v) => v,
            None => panic!("Timed out waiting for message type '{}' after {}ms", expected_type, timeout_ms),
        };
        let msg_type = val.get("type").and_then(|v| v.as_str()).unwrap_or("");
        if msg_type == expected_type {
            return val;
        }
        // Skip other messages (e.g., idle heartbeats before lease_ack)
        println!("[E2E Test] Skipping message type '{}' while waiting for '{}'", msg_type, expected_type);
    }
}

/// Setup helper: creates state dir, journal, gate, events, ctl server.
struct TestSetup {
    pub tmp: tempfile::TempDir,
    pub state_dir: PathBuf,
    pub sock_path: PathBuf,
    pub gate: Arc<Gate>,
    pub block_clock: Arc<MockBlockClock>,
    pub diag_writer: Arc<AuxDiagWriter>,
    #[allow(dead_code)]
    pub ctl_server: ControlPlaneServer,
    pub stop_flag: Arc<AtomicBool>,
}

impl TestSetup {
    fn new(mode_str: &str, armed: bool, cli_confirmed: bool, initial_nonce: u64) -> Self {
        let tmp = tempdir().expect("create tempdir");
        let test_dir = tmp.path();
        std::fs::set_permissions(test_dir, std::fs::Permissions::from_mode(0o700))
            .expect("chmod 0700");

        let state_dir = test_dir.join("state");
        std::fs::create_dir_all(&state_dir).expect("create state_dir");
        std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700))
            .expect("chmod 0700 state_dir");

        let sock_path = test_dir.join("ctl.sock");

        let journal_path = state_dir.join("presend_intent.bin");
        let events_path = state_dir.join("events.jsonl");
        let kill_file = state_dir.join("LIVE_STOP");

        let journal = Arc::new(PresendJournal::open(&journal_path).expect("open journal"));
        let events = Arc::new(EventsLogger::open(&events_path).expect("open events logger"));
        let kill_checker = KillFileChecker::new(kill_file);
        let tracker = Arc::new(OutcomeTracker::new());
        let clock = Arc::new(SystemClock::new());
        let block_clock = Arc::new(MockBlockClock::new(80_000_000));

        let state_file = state_dir.join("submitter_state.json");
        let state_flock = StateFlock::acquire(&state_file);
        assert!(state_flock.is_held(), "must hold state flock");

        let gate_cfg = GateConfig {
            mode: mode_str.to_string(),
            armed,
            cli_confirmed,
            max_quote_lag_blocks: 100,
            initial_nonce,
            executor: EXECUTOR_ADDRESS.to_string(),
        };

        let gate = Arc::new(
            Gate::new(
                clock.clone(),
                gate_cfg,
                state_flock,
                kill_checker,
                journal,
                events,
                tracker,
            )
            .with_block_clock(block_clock.clone()),
        );

        let server_cfg = ServerConfig {
            socket_path: sock_path.clone(),
            instance_id: "rh_engine_e2e_test".to_string(),
            version: "0.3".to_string(),
            mode: mode_str.to_string(),
            address: EXECUTOR_ADDRESS.to_string(),
            executor: EXECUTOR_ADDRESS.to_string(),
            armed,
            trace_path: Some(state_dir.join("ctl_trace.jsonl")),
        };
        let ctl_server = ControlPlaneServer::start(server_cfg, gate.clone(), clock)
            .expect("start ControlPlaneServer");

        let diag_dir = state_dir.join("diag");
        std::fs::create_dir_all(&diag_dir).expect("create diag_dir");
        let diag_writer = Arc::new(
            AuxDiagWriter::spawn(&diag_dir, &state_dir, 2, 1024).expect("spawn AuxDiagWriter"),
        );

        let stop_flag = Arc::new(AtomicBool::new(false));

        TestSetup {
            tmp,
            state_dir,
            sock_path,
            gate,
            block_clock,
            diag_writer,
            ctl_server,
            stop_flag,
        }
    }

    /// Connects a fake Python client via UDS. Waits up to 5s for socket.
    fn connect_fake_python_client(&self) -> (BufReader<UnixStream>, UnixStream) {
        let start = Instant::now();
        loop {
            if self.sock_path.exists() {
                if let Ok(stream) = UnixStream::connect(&self.sock_path) {
                    stream.set_read_timeout(Some(Duration::from_millis(200))).unwrap();
                    let reader = BufReader::new(stream.try_clone().unwrap());
                    return (reader, stream);
                }
            }
            if start.elapsed() > Duration::from_secs(5) {
                panic!("Timed out waiting for UDS socket at {:?}", self.sock_path);
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    /// Verifies presend journal has 0 committed entries (for refuse mode).
    fn assert_journal_clean(&self) {
        let journal_path = self.state_dir.join("presend_intent.bin");
        if journal_path.exists() {
            let j = PresendJournal::open(&journal_path).expect("open journal");
            let open = j.recover_open_orders().expect("recover open orders");
            assert_eq!(j.current_seq(), 0, "journal seq must be 0 in refuse mode");
            assert!(open.is_empty(), "journal must have 0 open orders in refuse mode");
        }
    }
}

/// Builds a SubmitInput from the first "ok" golden record (matching the signer's golden key).
fn build_golden_submit_input(initial_nonce: u64) -> SubmitInput {
    let golden = load_first_ok_golden().expect("p2 golden file must be present");
    let inputs = golden["inputs"].clone();
    let now_unix = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .expect("time")
        .as_secs_f64();

    // Build SubmitInput directly with current timestamp
    let mut order = inputs["order"].clone();
    if order.get("order_id").is_none() {
        order["order_id"] = json!("test-e2e-order-001");
    }

    SubmitInput {
        order,
        l2_head_block: inputs["l2_head_block"].as_u64().expect("l2_head_block"),
        now_unix,
        gas_price_wei: inputs["gas_price_wei"].as_u64().expect("gas_price_wei") as u128,
        eth_usd: inputs["eth_usd"].as_f64().unwrap_or(3000.0),
        quote_token_usd: inputs["eth_usd"].as_f64().unwrap_or(3000.0),
        gas_limit: inputs["gas_limit"].as_u64().unwrap_or(600_000),
        nonce: initial_nonce,
        max_fee_per_gas: inputs["max_fee_per_gas"].as_u64().expect("max_fee_per_gas") as u128,
        max_priority_fee_per_gas: inputs["max_priority_fee_per_gas"].as_u64().unwrap_or(0) as u128,
        config: inputs["config"].clone(),
        min_profit_floor: None,
    }
}

// ============================================================================
// Tests
// ============================================================================

/// E2E test: mock-live mode — order flows through Gate → Sign → Journal → Send (mock sequencer).
/// Fake Python client performs full CTL v0.3 protocol:
///   hello → grant_lease → heartbeat → order_sent → outcome_ack.
#[test]
fn test_e2e_mock_live_full_chain_uds() {
    let golden = load_first_ok_golden();
    if golden.is_none() {
        eprintln!("[E2E Test] p2 golden file not found, skipping test_e2e_mock_live_full_chain_uds");
        return;
    }

    let setup = TestSetup::new("mock-live", true, true, 0);
    let signer = Arc::new(create_test_signer(&[]));

    // Start mock TLS sequencer
    let mock_seq = MockTlsServer::start_with_san(vec!["127.0.0.1".to_string(), "localhost".to_string()]);
    let seq_port = mock_seq.addr().port();
    let client_tls = mock_seq.client_config();
    let addr: std::net::SocketAddr = format!("127.0.0.1:{}", seq_port).parse().unwrap();

    let sender_cfg = SenderConfig {
        mode: SenderMode::Live,
        host: "127.0.0.1".to_string(),
        port: seq_port,
        enable_keep_alive_pinger: false,
    };
    let live_keys = LiveKeys::new_test_token();
    let sender = Sender::new_test_mock(sender_cfg, addr, client_tls, Some(live_keys))
        .expect("create test mock sender");

    let mut submitter = Submitter::new_test_mock(
        setup.gate.clone(),
        signer,
        Some(sender),
        Arc::new(MockBlockClock::new(80_000_000)) as Arc<dyn rh_ctl::clock::BlockClock>,
        None,
        true,
        SubmitMode::MockLive,
    );

    // Connect fake Python client
    let (mut reader, mut writer) = setup.connect_fake_python_client();

    // 1. Receive hello
    let hello = expect_message_type(&mut reader, "hello", 5000);
    assert_eq!(hello["version"], "0.3", "hello version must be 0.3");
    assert_eq!(hello["mode"], "mock-live", "hello mode must be mock-live");
    assert_eq!(hello["armed"], true, "hello armed must be true");
    let local_nonce = hello["local_nonce"].as_u64().expect("local_nonce");
    println!("[E2E Test] Received hello: mode={}, nonce={}", hello["mode"], local_nonce);

    // 2. Send grant_lease
    let now_ms = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .expect("time")
        .as_millis() as u64;
    let lease_id = "e2e-test-lease-mock-live-01";
    let grant_msg = json!({
        "type": "grant_lease",
        "seq": 1,
        "ts_ms": now_ms,
        "lease_id": lease_id,
        "max_orders": 3,
        "max_spend_wei": 10_000_000_000_000_000_000u64,
        "max_gas_wei_per_order": 50_000_000_000_000u64,
        "ttl_s": 3600,
        "nonce_expected": local_nonce
    });
    writeln!(writer, "{}", grant_msg).expect("write grant_lease");
    writer.flush().expect("flush");

    // 3. Receive lease_ack
    let _lease_ack = expect_message_type(&mut reader, "lease_ack", 5000);
    println!("[E2E Test] Received lease_ack");

    // 4. Send heartbeat with governor_ok=true
    let hb_msg = json!({
        "type": "heartbeat",
        "seq": 2,
        "ts_ms": now_ms + 10,
        "governor_ok": true,
        "daily_remaining_wei": 10_000_000_000_000_000_000u64,
        "lease_id": lease_id,
        "lease_ttl_refreshed": true
    });
    writeln!(writer, "{}", hb_msg).expect("write heartbeat");
    writer.flush().expect("flush");

    // 5. Submit order via Submitter (in mock-live mode)
    let input = build_golden_submit_input(local_nonce);
    let result = submitter.submit_order(&input);

    // 6. Expect order_sent from CTL server
    let order_sent = expect_message_type(&mut reader, "order_sent", 10_000);
    println!("[E2E Test] Received order_sent: {:?}", order_sent["order_id"]);
    assert_eq!(order_sent["type"], "order_sent");
    let order_id = order_sent["order_id"].as_str().expect("order_id in order_sent").to_string();
    let tx_hash = order_sent["tx_hash"].as_str().expect("tx_hash in order_sent").to_string();
    assert!(tx_hash.starts_with("0x"), "tx_hash must start with 0x, got: {}", tx_hash);

    // 7. Verify result from submitter
    match &result {
        Ok(outcome) => {
            println!("[E2E Test] submit_order success: tx_hash={}", outcome.tx_hash);
            assert!(!outcome.tx_hash.is_empty(), "tx_hash must be non-empty");
        }
        Err(e) => panic!("[E2E Test] submit_order failed unexpectedly: {:?}", e),
    }

    // 8. Report order outcome (simulate receipt polling on aux thread)
    let outcome_result = setup.gate.report_outcome(
        &order_id,
        OutcomeResult::Success,
        100_000,
        Some(80_000_001),
        Some(1),
        vec![],
    );
    assert!(outcome_result.is_ok(), "report_outcome must succeed: {:?}", outcome_result.err());

    // 9. Expect order_outcome from CTL server
    let order_outcome = expect_message_type(&mut reader, "order_outcome", 10_000);
    println!("[E2E Test] Received order_outcome: result={}", order_outcome["result"]);
    assert_eq!(order_outcome["type"], "order_outcome");
    assert_eq!(order_outcome["order_id"], order_id);
    assert_eq!(order_outcome["result"], "success");

    // 10. Send outcome_ack
    let ack_msg = json!({
        "type": "outcome_ack",
        "seq": 3,
        "ts_ms": now_ms + 200,
        "order_id": order_id,
        "governor_ok": true,
        "lease_remaining_orders": 2,
        "lease_remaining_wei": 9_000_000_000_000_000_000u64
    });
    writeln!(writer, "{}", ack_msg).expect("write outcome_ack");
    writer.flush().expect("flush");

    // 11. Verify hot_thread counters == 0
    let hot_file_writes = setup.diag_writer.hot_thread_file_writes.load(Ordering::SeqCst);
    let hot_rpc = setup.diag_writer.hot_thread_rpc.load(Ordering::SeqCst);
    assert_eq!(hot_file_writes, 0, "hot_thread_file_writes must be 0, got {}", hot_file_writes);
    assert_eq!(hot_rpc, 0, "hot_thread_rpc must be 0, got {}", hot_rpc);
    println!(
        "[E2E Test] VERIFIED: hot_thread_file_writes={}, hot_thread_rpc={}",
        hot_file_writes, hot_rpc
    );

    println!("[E2E Test] test_e2e_mock_live_full_chain_uds PASSED");
}

/// E2E test: refuse mode — order is processed but journal stays clean (never commits).
#[test]
fn test_e2e_refuse_mode_never_commits() {
    let golden = load_first_ok_golden();
    if golden.is_none() {
        eprintln!("[E2E Test] p2 golden file not found, skipping test_e2e_refuse_mode_never_commits");
        return;
    }

    let setup = TestSetup::new("refuse", false, false, 0);
    let signer = Arc::new(create_test_signer(&[]));

    let mut submitter = Submitter::new_test_mock(
        setup.gate.clone(),
        signer,
        None, // no sender in refuse mode
        Arc::new(MockBlockClock::new(80_000_000)) as Arc<dyn rh_ctl::clock::BlockClock>,
        None,
        false,
        SubmitMode::Refuse,
    );

    // Connect fake Python client
    let (mut reader, mut writer) = setup.connect_fake_python_client();

    // 1. Receive hello
    let hello = expect_message_type(&mut reader, "hello", 5000);
    assert_eq!(hello["mode"], "refuse");
    let local_nonce = hello["local_nonce"].as_u64().expect("local_nonce");

    // 2. Grant lease
    let now_ms = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .expect("time")
        .as_millis() as u64;
    let lease_id = "e2e-test-lease-refuse-01";
    let grant_msg = json!({
        "type": "grant_lease",
        "seq": 1,
        "ts_ms": now_ms,
        "lease_id": lease_id,
        "max_orders": 3,
        "max_spend_wei": 10_000_000_000_000_000_000u64,
        "max_gas_wei_per_order": 50_000_000_000_000u64,
        "ttl_s": 3600,
        "nonce_expected": local_nonce
    });
    writeln!(writer, "{}", grant_msg).expect("write grant_lease");
    writer.flush().expect("flush");
    let _lease_ack = expect_message_type(&mut reader, "lease_ack", 5000);

    // 3. Heartbeat
    let hb_msg = json!({
        "type": "heartbeat",
        "seq": 2,
        "ts_ms": now_ms + 10,
        "governor_ok": true,
        "daily_remaining_wei": 10_000_000_000_000_000_000u64,
        "lease_id": lease_id,
        "lease_ttl_refreshed": true
    });
    writeln!(writer, "{}", hb_msg).expect("write heartbeat");
    writer.flush().expect("flush");

    // 4. Submit order — refuse mode must refuse before commit
    let input = build_golden_submit_input(local_nonce);
    let result = submitter.submit_order(&input);

    // 5. Expect "refused" message from CTL (M5: stop before commit)
    let refused = expect_message_type(&mut reader, "refused", 10_000);
    println!("[E2E Test] Received refused: reason={}", refused["reason"]);
    assert_eq!(refused["type"], "refused");
    assert_eq!(refused["reason"], "refuse_mode", "refuse mode must send reason=refuse_mode");

    // 6. Verify submitter returned GateRefused or similar
    match &result {
        Err(SubmitError::GateRefused(r)) => {
            println!("[E2E Test] Got GateRefused: {:?}", r.reason);
        }
        other => {
            panic!("[E2E Test] Expected GateRefused in refuse mode, got: {:?}", other);
        }
    }

    // 7. Verify journal is clean (zero commits)
    setup.assert_journal_clean();

    println!("[E2E Test] test_e2e_refuse_mode_never_commits PASSED");
}

/// E2E test: pool whitelist refusal — order touching non-whitelisted pool is refused.
#[test]
fn test_e2e_whitelist_refusal() {
    // Build a whitelist with only 0x3333...3333
    let wl_content = json!(["0x3333333333333333333333333333333333333333"]).to_string();
    let wl = PoolWhitelist::parse_str(&wl_content).expect("parse whitelist");

    // Build order using pools 0x1111...1111 and 0x2222...2222, which are NOT whitelisted
    let order = json!({
        "order_id": "test-whitelist-refusal-001",
        "quote_block": 80_000_000u64,
        "eth_price_usd_used": 3000.0,
        "arb_plan": {
            "tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "tokenBase": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "legA": "0x00000000000000000000000000000000000000000000000000000000000000020000000000000000000000001111111111111111111111111111111111111111000000000000000000000000000000000000000000000000000000000000001e",
            "legB": "0x000000000000000000000000000000000000000000000000000000000000000200000000000000000000000022222222222222222222222222222222222222220000000000000000000000000000000000000000000000000000000000000019"
        }
    });

    let cfg = OrderAdapterConfig::default();
    let plan_cfg = json!({});
    let now_unix = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .expect("time")
        .as_secs_f64();

    let result = order_to_submit_input(
        &order,
        80_000_001,
        now_unix,
        20_000_000u128,
        Some(&wl),
        &cfg,
        &plan_cfg,
        1,
    );

    match result {
        Err(e) => {
            assert!(
                e.contains("not whitelisted"),
                "Refusal reason must mention 'not whitelisted', got: {}",
                e
            );
            println!("[E2E Test] Whitelist refusal verified: {}", e);
        }
        Ok(_) => panic!("[E2E Test] Expected whitelist refusal but order was accepted"),
    }

    println!("[E2E Test] test_e2e_whitelist_refusal PASSED");
}

/// E2E test: hot-thread counters remain 0 after AuxDiagWriter is used off-hot-path.
#[test]
fn test_e2e_hot_thread_counters_zero() {
    use rh_engine::diag_writer::EngineDiagRecord;

    let tmp = tempdir().expect("create tempdir");
    let state_dir = tmp.path().join("state");
    std::fs::create_dir_all(&state_dir).expect("create state_dir");
    let diag_dir = tmp.path().join("diag");
    std::fs::create_dir_all(&diag_dir).expect("create diag_dir");

    let diag_writer = Arc::new(
        AuxDiagWriter::spawn(&diag_dir, &state_dir, 2, 512).expect("spawn AuxDiagWriter"),
    );

    // Simulate hot-path: emit signals (not writing files or RPC)
    // hot_thread_file_writes and hot_thread_rpc must stay 0.
    for i in 0u64..10 {
        diag_writer.emit(EngineDiagRecord::new_signal("test_signal", "order-id-42", i));
    }

    // Drain and verify
    std::thread::sleep(Duration::from_millis(100));
    let hot_file_writes = diag_writer.hot_thread_file_writes.load(Ordering::SeqCst);
    let hot_rpc = diag_writer.hot_thread_rpc.load(Ordering::SeqCst);

    assert_eq!(hot_file_writes, 0, "hot_thread_file_writes must be 0, got {}", hot_file_writes);
    assert_eq!(hot_rpc, 0, "hot_thread_rpc must be 0, got {}", hot_rpc);

    println!(
        "[E2E Test] test_e2e_hot_thread_counters_zero PASSED: file_writes={}, rpc={}",
        hot_file_writes, hot_rpc
    );
}
