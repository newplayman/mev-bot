use crate::clock::{Clock, MockClock};
use crate::events::EventsLogger;
use crate::flock::StateFlock;
use crate::gate::{CheckOrder, Gate, GateConfig, Permit};
use crate::journal::PresendJournal;
use crate::kill_file::KillFileChecker;
use crate::tracker::OutcomeTracker;
use crate::types::{GrantLease, Heartbeat, OutcomeAck, OutcomeResult};
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

pub struct TestGateEnv {
    _temp_dir: tempfile::TempDir,
    pub sock_path: PathBuf,
    pub state_file: PathBuf,
    pub kill_file: PathBuf,
    pub journal_path: PathBuf,
    pub events_path: PathBuf,
    pub clock: Arc<MockClock>,
    pub gate: Arc<Gate>,
    nonce_snapshot: Arc<crate::nonce::AtomicNonceSnapshot>,
    last_order_id: Mutex<Option<String>>,
}

impl TestGateEnv {
    pub fn new(initial_nonce: u64) -> Self {
        let temp_dir = tempfile::tempdir().expect("create temp dir");
        std::fs::set_permissions(temp_dir.path(), std::fs::Permissions::from_mode(0o700))
            .expect("set 0700");

        let sock_path = temp_dir.path().join("ctl.sock");
        let state_file = temp_dir.path().join("submitter_state.json");
        let kill_file = temp_dir.path().join("LIVE_STOP");
        let journal_path = temp_dir.path().join("presend_intent.bin");
        let events_path = temp_dir.path().join("events.jsonl");

        let clock = Arc::new(MockClock::new(1000));
        let state_flock = StateFlock::acquire(&state_file);
        let kill_checker = KillFileChecker::new(kill_file.clone());
        let journal = Arc::new(PresendJournal::open(&journal_path).expect("open journal"));
        let events = Arc::new(EventsLogger::open(&events_path).expect("open events"));
        let tracker = Arc::new(OutcomeTracker::new());

        let cfg = GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 100,
            max_head_age_ms: 300,
            initial_nonce,
            executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
            require_nonce_snapshot: true,
            nonce_ahead_grace_ns: 500_000_000,
            poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        };

        let gate = Arc::new(Gate::new(
            clock.clone(),
            cfg,
            state_flock,
            kill_checker,
            journal,
            events,
            tracker,
        ));

        let snapshot = Arc::new(crate::nonce::AtomicNonceSnapshot::new(
            initial_nonce,
            0,
            clock.monotonic_now_ns(),
        ));
        gate.set_nonce_snapshot(snapshot.clone());

        // Grant active lease and send valid heartbeat
        gate.grant_lease(&GrantLease {
            seq: 1,
            ts_ms: 1000,
            lease_id: "lease-test-01".to_string(),
            max_orders: 100_000,
            max_spend_wei: 10_000_000_000_000_000, // <= ABSOLUTE_MAX_SPEND_WEI (1e16)
            max_gas_wei_per_order: 100_000_000_000_000,
            ttl_s: 3600,
            nonce_expected: initial_nonce,
        })
        .expect("grant initial lease");

        gate.process_heartbeat(&Heartbeat {
            seq: 2,
            ts_ms: 1000,
            governor_ok: true,
            daily_remaining_wei: 1_000_000_000_000_000_000,
            lease_id: Some("lease-test-01".to_string()),
            lease_ttl_refreshed: true,
        });

        Self {
            _temp_dir: temp_dir,
            sock_path,
            state_file,
            kill_file,
            journal_path,
            events_path,
            clock,
            gate,
            nonce_snapshot: snapshot,
            last_order_id: Mutex::new(None),
        }
    }

    pub fn refresh_nonce_snapshot(&self, pending_count: u64) {
        self.nonce_snapshot
            .update(pending_count, 0, self.clock.monotonic_now_ns());
    }

    pub fn new_unpolled(initial_nonce: u64) -> Self {
        let env = Self::new(initial_nonce);
        env.gate.clear_nonce_snapshot_for_test();
        env
    }

    pub fn complete_order(&self, order_id: &str) {
        let _ = self.gate.report_outcome(
            order_id,
            OutcomeResult::Success,
            100,
            Some(100),
            Some(1),
            Vec::new(),
        );
        self.gate.process_outcome_ack(&OutcomeAck {
            seq: self.gate.next_seq(),
            ts_ms: self.clock.wall_now_ms(),
            order_id: order_id.to_string(),
            governor_ok: true,
            lease_remaining_orders: 100_000,
            lease_remaining_wei: 1_000_000_000_000_000_000_000,
        });
    }

    pub fn issue_committed_permit<'a>(
        &'a self,
        order: &'a CheckOrder,
        tx_hash: &str,
    ) -> Permit<'a> {
        if let Some(prev) = self.last_order_id.lock().unwrap().take() {
            self.complete_order(&prev);
        }

        self.gate.set_local_nonce_for_test(order.nonce);
        self.refresh_nonce_snapshot(order.nonce);

        let mut permit = self.gate.check_and_reserve(order).expect("check_and_reserve failed");
        self.gate
            .commit_sent(&mut permit, tx_hash.to_string(), 1000)
            .expect("commit_sent failed");

        *self.last_order_id.lock().unwrap() = Some(order.order_id.clone());
        permit
    }
}
