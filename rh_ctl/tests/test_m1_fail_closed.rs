use rh_ctl::clock::MockClock;
use rh_ctl::Clock;
use rh_ctl::error::RefusalReason;
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{CheckOrder, Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::tracker::OutcomeTracker;
use rh_ctl::types::{GrantLease, Heartbeat};
use std::os::unix::fs::PermissionsExt;
use std::sync::Arc;

struct TestEnv {
    _temp_dir: tempfile::TempDir,
    clock: Arc<MockClock>,
    state_file: std::path::PathBuf,
    kill_file: std::path::PathBuf,
    journal_path: std::path::PathBuf,
    events_path: std::path::PathBuf,
}

impl TestEnv {
    fn new() -> Self {
        let temp_dir = tempfile::tempdir().expect("create temp dir");
        std::fs::set_permissions(temp_dir.path(), std::fs::Permissions::from_mode(0o700))
            .expect("set 0700");
        let state_file = temp_dir.path().join("submitter_state.json");
        let kill_file = temp_dir.path().join("LIVE_STOP");
        let journal_path = temp_dir.path().join("presend_intent.bin");
        let events_path = temp_dir.path().join("events.jsonl");
        let clock = Arc::new(MockClock::new(1000));
        Self {
            _temp_dir: temp_dir,
            clock,
            state_file,
            kill_file,
            journal_path,
            events_path,
        }
    }

    fn make_gate(&self, config: GateConfig) -> Arc<Gate> {
        let state_flock = StateFlock::acquire(&self.state_file);
        let kill_checker = KillFileChecker::new(self.kill_file.clone());
        let journal = Arc::new(PresendJournal::open(&self.journal_path).expect("open journal"));
        let events = Arc::new(EventsLogger::open(&self.events_path).expect("open events"));
        let tracker = Arc::new(OutcomeTracker::new());
        Arc::new(Gate::new(
            self.clock.clone(),
            config,
            state_flock,
            kill_checker,
            journal,
            events,
            tracker,
        ))
    }
}

#[test]
fn test_gate_send_capable_without_poller_refuses_to_permit() {
    let env = TestEnv::new();
    let gate_cfg = GateConfig {
        mode: "live".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 100,
        max_head_age_ms: 300,
        initial_nonce: 100,
        executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        require_nonce_snapshot: true,
        nonce_ahead_grace_ns: 0,
        poller_stale_bound_ns: 0,
        poller_continuous_stale_halt_ns: 0,
    };
    let gate = env.make_gate(gate_cfg);

    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-live-01".to_string(),
        max_orders: 100,
        max_spend_wei: 10_000_000_000_000_000,
        max_gas_wei_per_order: 100_000_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    })
    .expect("grant lease");

    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000_000_000_000_000,
        lease_id: Some("lease-live-01".to_string()),
        lease_ttl_refreshed: true,
    });

    let order = CheckOrder {
        order_id: "m1-send-no-poller".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: (env.clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };

    let res = gate.check_and_reserve(&order);
    assert!(res.is_err(), "Gate in send-capable mode MUST refuse order when no poller is attached");
    let err = res.unwrap_err();
    assert_eq!(
        err.reason,
        RefusalReason::NoncePollerStale,
        "ANTI-FABRICATION: refusal reason must be NoncePollerStale, got {:?}",
        err.reason
    );
}

#[test]
fn test_gate_shadow_mode_without_poller_is_unaffected() {
    let env = TestEnv::new();
    let shadow_cfg = GateConfig {
        mode: "shadow".to_string(),
        armed: false,
        cli_confirmed: false,
        max_quote_lag_blocks: 100,
        max_head_age_ms: 300,
        initial_nonce: 100,
        executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        require_nonce_snapshot: false,
        nonce_ahead_grace_ns: 0,
        poller_stale_bound_ns: 0,
        poller_continuous_stale_halt_ns: 0,
    };
    let gate = env.make_gate(shadow_cfg);

    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: env.clock.wall_now_ms(),
        lease_id: "lease-shadow-01".to_string(),
        max_orders: 100,
        max_spend_wei: 10_000_000_000_000_000,
        max_gas_wei_per_order: 100_000_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    })
    .expect("grant lease");

    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: env.clock.wall_now_ms(),
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000_000_000_000_000,
        lease_id: Some("lease-shadow-01".to_string()),
        lease_ttl_refreshed: true,
    });

    let order = CheckOrder {
        order_id: "m1-shadow-order".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: (env.clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };

    let res = gate.check_and_reserve(&order);
    assert!(res.is_ok(), "Shadow mode without poller must be unaffected and succeed: {:?}", res.err());
}

#[test]
fn test_gate_refuse_mode_without_poller_is_unaffected() {
    let env = TestEnv::new();
    let refuse_cfg = GateConfig {
        mode: "refuse".to_string(),
        armed: false,
        cli_confirmed: false,
        max_quote_lag_blocks: 100,
        max_head_age_ms: 300,
        initial_nonce: 100,
        executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        require_nonce_snapshot: false,
        nonce_ahead_grace_ns: 0,
        poller_stale_bound_ns: 0,
        poller_continuous_stale_halt_ns: 0,
    };
    let gate = env.make_gate(refuse_cfg);

    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: env.clock.wall_now_ms(),
        lease_id: "lease-refuse-01".to_string(),
        max_orders: 100,
        max_spend_wei: 10_000_000_000_000_000,
        max_gas_wei_per_order: 100_000_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    })
    .expect("grant lease");

    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: env.clock.wall_now_ms(),
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000_000_000_000_000,
        lease_id: Some("lease-refuse-01".to_string()),
        lease_ttl_refreshed: true,
    });

    let order = CheckOrder {
        order_id: "m1-refuse-order".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: (env.clock.wall_now_ms() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000,
    };

    let res = gate.check_and_reserve(&order);
    assert!(res.is_ok(), "Refuse mode without poller must be unaffected and succeed: {:?}", res.err());
}
