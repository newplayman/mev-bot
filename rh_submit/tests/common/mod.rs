#![allow(dead_code)]

use rh_ctl::clock::{MockBlockClock, MockClock};
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::tracker::OutcomeTracker;
use rh_ctl::types::{GrantLease, Heartbeat};
use rh_ctl::Clock;
#[cfg(feature = "test-mock")]
use rh_sender::mock_server::MockTlsServer;
use rh_sender::types::{LiveKeys, Mode as SenderMode};
use rh_sender::{Sender, SenderConfig};
use rh_signer::key::load_key_file_with_expected_address;
use rh_signer::signer::ExecutorSigner;
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs::File;
use std::io::Write;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::Arc;

pub const TEST_SIGNER_ADDRESS: &str = "0xeBbd172E9608706716E174b32C7DEeCa5aa6cD2C";
pub const TEST_SEED: &[u8] = b"p2_golden_deterministic_test_seed_15dbb6e_offline_only";
pub const EXECUTOR_ADDRESS: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

pub fn get_golden_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("parent of rh_submit")
        .join("tools/live/golden/p2_golden_15dbb6e.jsonl")
}

pub fn derive_test_key_bytes() -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(TEST_SEED);
    hasher.finalize().into()
}

pub fn create_test_signer() -> ExecutorSigner {
    let key_bytes = derive_test_key_bytes();
    let key_hex = hex::encode(key_bytes);

    let tmp = tempfile::tempdir().expect("tempdir");
    let dir = tmp.path();
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let key_file = dir.join("test_key.txt");
    {
        let mut f = File::create(&key_file).unwrap();
        f.write_all(format!("0x{}\n", key_hex).as_bytes()).unwrap();
    }
    std::fs::set_permissions(&key_file, std::fs::Permissions::from_mode(0o600)).unwrap();

    let key = load_key_file_with_expected_address(&key_file, TEST_SIGNER_ADDRESS).expect("valid test key");

    let allowed_tokens = vec![
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(), // WETH
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(), // USDC
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(), // USDT
    ];

    let allowed_pools = vec![
        "0x1111111111111111111111111111111111111111".to_string(),
        "0x2222222222222222222222222222222222222222".to_string(),
        "0x3333333333333333333333333333333333333333".to_string(),
        "0x4444444444444444444444444444444444444444".to_string(),
        "0x5555555555555555555555555555555555555555".to_string(),
        "0x77c25b9386d47de62e0155c393696e9f43f7e6d036c6ca52f66735ccbb8808a7".to_string(),
        "0xfcfae8fa0bd6da961bcf5d990f27690932deac4f093e99bf3e871691c6586593".to_string(),
        "0x0e492ab6dafd5a263afd4449e73e89145182704728c61725e81914e4bbbfeeb6".to_string(),
    ];

    let mut max_amount_in = HashMap::new();
    max_amount_in.insert(
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        500_000_000,
    );
    max_amount_in.insert(
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(),
        500_000_000,
    );
    max_amount_in.insert(
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
        10_000_000_000_000_000_000,
    );

    ExecutorSigner::new(
        key,
        TEST_SIGNER_ADDRESS,
        EXECUTOR_ADDRESS,
        &allowed_tokens,
        &allowed_pools,
        &max_amount_in,
        3_000_000,
        1_000_000_000,
        120,
        600,
    )
    .expect("test signer creation")
}

#[allow(dead_code)]
pub struct TestEnv {
    pub temp_dir: tempfile::TempDir,
    pub state_file: PathBuf,
    pub kill_file: PathBuf,
    pub journal_path: PathBuf,
    pub journal: Arc<PresendJournal>,
    pub events_path: PathBuf,
    pub sock_path: PathBuf,
    pub clock: Arc<MockClock>,
    pub block_clock: Arc<MockBlockClock>,
    pub gate: Arc<Gate>,
}

impl TestEnv {
    pub fn new(initial_nonce: u64) -> Self {
        let temp_dir = tempfile::tempdir().expect("create temp dir");
        std::fs::set_permissions(temp_dir.path(), std::fs::Permissions::from_mode(0o700))
            .expect("set 0700 permissions");

        let state_file = temp_dir.path().join("submitter_state.json");
        let kill_file = temp_dir.path().join("LIVE_STOP");
        let journal_path = temp_dir.path().join("presend_intent.bin");
        let events_path = temp_dir.path().join("events.jsonl");
        let sock_path = temp_dir.path().join("ctl.sock");

        let clock = Arc::new(MockClock::new(1_700_000_000_000));
        let block_clock = Arc::new(MockBlockClock::new(80_507_010));
        let state_flock = StateFlock::acquire(&state_file);
        let kill_checker = KillFileChecker::new(kill_file.clone());
        let journal = Arc::new(PresendJournal::open(&journal_path).expect("open journal"));
        let events = Arc::new(EventsLogger::open(&events_path).expect("open events"));
        let tracker = Arc::new(OutcomeTracker::new());

        let gate_config = GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 100,
            max_head_age_ms: 300,
            initial_nonce,
            executor: EXECUTOR_ADDRESS.to_string(),
            require_nonce_snapshot: true,
            nonce_ahead_grace_ns: 500_000_000,
            poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        };

        let gate = Arc::new(
            Gate::new(
                clock.clone(),
                gate_config,
                state_flock,
                kill_checker,
                journal.clone(),
                events,
                tracker,
            )
            .with_block_clock(block_clock.clone()),
        );

        let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
            initial_nonce,
            0,
            clock.monotonic_now_ns(),
        ));
        gate.set_nonce_snapshot(snapshot);

        // Initial lease grant and heartbeat so gate is ready for orders
        gate.grant_lease(&GrantLease {
            seq: 1,
            ts_ms: clock.wall_now_ms(),
            lease_id: "lease-test-submit".to_string(),
            max_orders: 100_000,
            max_spend_wei: 10_000_000_000_000_000, // 0.01 ETH = ABSOLUTE_MAX_SPEND_WEI
            max_gas_wei_per_order: 100_000_000_000_000_000, // 0.1 ETH
            ttl_s: 3600,
            nonce_expected: initial_nonce,
        })
        .expect("initial grant lease");

        gate.process_heartbeat(&Heartbeat {
            seq: 2,
            ts_ms: clock.wall_now_ms(),
            governor_ok: true,
            daily_remaining_wei: 1_000_000_000_000_000_000_000,
            lease_id: Some("lease-test-submit".to_string()),
            lease_ttl_refreshed: true,
        });

        Self {
            temp_dir,
            state_file,
            kill_file,
            journal_path,
            journal,
            events_path,
            sock_path,
            clock,
            block_clock,
            gate,
        }
    }

    pub fn align_with_input(&self, input: &rh_submit::SubmitInput) {
        self.clock.set_wall_ms((input.now_unix * 1000.0) as u64);
        self.block_clock.set_head_block(input.l2_head_block);
        self.gate.set_last_seen_head_for_test(0);
        self.gate.set_local_nonce_for_test(input.nonce);
        self.gate.set_nonce_snapshot(Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
            input.nonce,
            0,
            self.clock.monotonic_now_ns(),
        )));
    }

    pub fn new_unleased(initial_nonce: u64) -> Self {
        let temp_dir = tempfile::tempdir().expect("create temp dir");
        std::fs::set_permissions(temp_dir.path(), std::fs::Permissions::from_mode(0o700))
            .expect("set 0700 permissions");

        let state_file = temp_dir.path().join("submitter_state.json");
        let kill_file = temp_dir.path().join("LIVE_STOP");
        let journal_path = temp_dir.path().join("presend_intent.bin");
        let events_path = temp_dir.path().join("events.jsonl");
        let sock_path = temp_dir.path().join("ctl.sock");

        let clock = Arc::new(MockClock::new(1_700_000_000_000));
        let block_clock = Arc::new(MockBlockClock::new(80_507_010));
        let state_flock = StateFlock::acquire(&state_file);
        let kill_checker = KillFileChecker::new(kill_file.clone());
        let journal = Arc::new(PresendJournal::open(&journal_path).expect("open journal"));
        let events = Arc::new(EventsLogger::open(&events_path).expect("open events"));
        let tracker = Arc::new(OutcomeTracker::new());

        let gate_config = GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 100,
            max_head_age_ms: 300,
            initial_nonce,
            executor: EXECUTOR_ADDRESS.to_string(),
            require_nonce_snapshot: true,
            nonce_ahead_grace_ns: 500_000_000,
            poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        };

        let gate = Arc::new(
            Gate::new(
                clock.clone(),
                gate_config,
                state_flock,
                kill_checker,
                journal.clone(),
                events,
                tracker,
            )
            .with_block_clock(block_clock.clone()),
        );

        let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
            initial_nonce,
            0,
            clock.monotonic_now_ns(),
        ));
        gate.set_nonce_snapshot(snapshot);

        Self {
            temp_dir,
            state_file,
            kill_file,
            journal_path,
            journal,
            events_path,
            sock_path,
            clock,
            block_clock,
            gate,
        }
    }

    pub fn new_unpolled(initial_nonce: u64) -> Self {
        let env = Self::new(initial_nonce);
        env.gate.clear_nonce_snapshot_for_test();
        env
    }
}

pub struct TestEnvSystem {
    pub temp_dir: tempfile::TempDir,
    pub state_file: PathBuf,
    pub kill_file: PathBuf,
    pub journal_path: PathBuf,
    pub events_path: PathBuf,
    pub sock_path: PathBuf,
    pub clock: Arc<rh_ctl::clock::SystemClock>,
    pub block_clock: Arc<MockBlockClock>,
    pub gate: Arc<Gate>,
}

impl TestEnvSystem {
    pub fn new_unleased(initial_nonce: u64) -> Self {
        let temp_dir = tempfile::tempdir().expect("create temp dir");
        std::fs::set_permissions(temp_dir.path(), std::fs::Permissions::from_mode(0o700))
            .expect("set 0700 permissions");

        let state_file = temp_dir.path().join("submitter_state.json");
        let kill_file = temp_dir.path().join("LIVE_STOP");
        let journal_path = temp_dir.path().join("presend_intent.bin");
        let events_path = temp_dir.path().join("events.jsonl");
        let sock_path = temp_dir.path().join("ctl.sock");

        let clock = Arc::new(rh_ctl::clock::SystemClock::new());
        let block_clock = Arc::new(MockBlockClock::new(80_507_010));
        let state_flock = StateFlock::acquire(&state_file);
        let kill_checker = KillFileChecker::new(kill_file.clone());
        let journal = Arc::new(PresendJournal::open(&journal_path).expect("open journal"));
        let events = Arc::new(EventsLogger::open(&events_path).expect("open events"));
        let tracker = Arc::new(OutcomeTracker::new());

        let gate_config = GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 100,
            max_head_age_ms: 300,
            initial_nonce,
            executor: EXECUTOR_ADDRESS.to_string(),
            require_nonce_snapshot: true,
            nonce_ahead_grace_ns: 500_000_000,
            poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        };

        let gate = Arc::new(
            Gate::new(
                clock.clone(),
                gate_config,
                state_flock,
                kill_checker,
                journal,
                events,
                tracker,
            )
            .with_block_clock(block_clock.clone()),
        );

        let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
            initial_nonce,
            0,
            clock.monotonic_now_ns(),
        ));
        gate.set_nonce_snapshot(snapshot);

        Self {
            temp_dir,
            state_file,
            kill_file,
            journal_path,
            events_path,
            sock_path,
            clock,
            block_clock,
            gate,
        }
    }
}

#[cfg(feature = "test-mock")]
pub fn create_test_mock_sender(mock_server: &MockTlsServer, mode: SenderMode) -> (Sender, LiveKeys) {
    let cfg = SenderConfig {
        mode,
        host: "localhost".to_string(),
        port: mock_server.addr().port(),
        enable_keep_alive_pinger: false,
    };

    let keys = LiveKeys::new_test_token();
    let sender = Sender::new_test_mock(
        cfg,
        mock_server.addr(),
        mock_server.client_config(),
        Some(keys.clone()),
    )
    .expect("test sender creation");

    (sender, keys)
}

/// Golden orders predate the N1 tokenBase tax gate; tests that replay them provide known-zero tax.
pub fn golden_inputs(inputs: &serde_json::Value) -> serde_json::Value {
    let mut v = inputs.clone();
    if let Some(config) = v.get_mut("config").and_then(|c| c.as_object_mut()) {
        config.entry("executor_version").or_insert_with(|| serde_json::json!("v2"));
        config.entry("v2_guard_band").or_insert_with(|| serde_json::json!("profit_band"));
        config.entry("v2_guard_residual_cap").or_insert_with(|| serde_json::json!("on"));
        config.entry("v2_guard_residual_gas").or_insert_with(|| serde_json::json!("once"));
        config.entry("max_amount_in_by_asset").or_insert_with(|| serde_json::json!({
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 500000000,
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73": "10000000000000000000"
        }));
    }
    if let Some(order) = v.get_mut("order").and_then(|o| o.as_object_mut()) {
        order.entry("tax_status").or_insert_with(|| serde_json::json!("KNOWN"));
        order.entry("tax_deficit_bps_cheap").or_insert_with(|| serde_json::json!(0.0));
        order.entry("tax_deficit_bps_expensive").or_insert_with(|| serde_json::json!(0.0));
    }
    v
}

pub fn golden_record_line(line: &str) -> String {
    let mut record: serde_json::Value = serde_json::from_str(line).expect("parse golden record");
    if let Some(inputs) = record.get("inputs").cloned() {
        record["inputs"] = golden_inputs(&inputs);
    }
    serde_json::to_string(&record).expect("serialize normalized golden record")
}
