//! Unit & integration tests for L3 session limits and SignerLimits pre-signing gate enforcement.

use rh_ctl::clock::{Clock, MockClock};
use rh_ctl::error::{CtlError, RefusalReason};
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{CheckOrder, Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::tracker::OutcomeTracker;
use rh_ctl::types::*;
use std::os::unix::fs::PermissionsExt;
use std::sync::Arc;

const NONCE: u64 = 100;

struct Env {
    gate: Arc<Gate>,
    nonce_snapshot: Arc<rh_ctl::nonce::AtomicNonceSnapshot>,
    _tmp: tempfile::TempDir,
}

fn new_gate_with_limits(
    max_orders: Option<u64>,
    max_worst_gas_wei: Option<u128>,
    max_gas_limit: Option<u64>,
    max_fee_per_gas: Option<u128>,
) -> Env {
    let tmp = tempfile::tempdir().expect("tempdir");
    std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
    let clock = Arc::new(MockClock::new(1_000));
    let state_flock = StateFlock::acquire(&tmp.path().join("submitter_state.json"));
    let kill = KillFileChecker::new(tmp.path().join("LIVE_STOP"));
    let journal = Arc::new(PresendJournal::open(&tmp.path().join("presend_intent.bin")).unwrap());
    let events = Arc::new(EventsLogger::open(&tmp.path().join("events.jsonl")).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());
    let mut gate = Gate::new(
        clock.clone(),
        GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 2,
            max_head_age_ms: GateConfig::DEFAULT_MAX_HEAD_AGE_MS,
            initial_nonce: NONCE,
            executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".to_string(),
            require_nonce_snapshot: true,
            nonce_ahead_grace_ns: GateConfig::DEFAULT_NONCE_AHEAD_GRACE_NS,
            poller_stale_bound_ns: GateConfig::DEFAULT_POLLER_STALE_BOUND_NS,
            poller_continuous_stale_halt_ns: GateConfig::DEFAULT_POLLER_CONTINUOUS_STALE_HALT_NS,
        },
        state_flock,
        kill,
        journal,
        events,
        tracker,
    )
    .with_session_limits(max_orders, max_worst_gas_wei);
    let nonce_snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        NONCE,
        50,
        clock.monotonic_now_ns(),
    ));
    gate.set_nonce_snapshot(nonce_snapshot.clone());

    if let (Some(gas), Some(fee)) = (max_gas_limit, max_fee_per_gas) {
        gate = gate.with_signer_limits(gas, fee);
    }

    Env {
        gate: Arc::new(gate),
        nonce_snapshot,
        _tmp: tmp,
    }
}

fn grant(gate: &Gate, max_spend: u128, max_gas: u128, max_orders: u32) -> Result<LeaseAck, CtlError> {
    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-l3".to_string(),
        max_orders,
        max_spend_wei: max_spend,
        max_gas_wei_per_order: max_gas,
        ttl_s: 60,
        nonce_expected: gate.local_nonce(),
    })
}

fn beat(gate: &Gate) {
    gate.process_heartbeat(&Heartbeat {
        seq: 1,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000,
        lease_id: Some("lease-l3".to_string()),
        lease_ttl_refreshed: true,
    });
}

fn make_order(id: &str, nonce: u64, worst: u128) -> CheckOrder {
    CheckOrder {
        order_id: id.to_string(),
        quote_block: 50,
        head_block: 50,
        now_unix: 1.0,
        nonce,
        worst_case_wei: worst,
    }
}

#[test]
fn test_session_orders_limit_exceeded_halts_gate() {
    // Max 2 orders per session
    let env = new_gate_with_limits(Some(2), None, None, None);
    grant(&env.gate, 1_000_000_000, 500_000_000, 5).unwrap();
    beat(&env.gate);

    // Order 1
    let o1 = make_order("ord-1", NONCE, 100_000);
    let mut p1 = env.gate.check_and_reserve(&o1).expect("reserve ord-1");
    env.gate
        .commit_sent(&mut p1, "0x1111".to_string(), 10)
        .expect("commit ord-1");
    assert_eq!(env.gate.session_orders_count(), 1);
    assert!(!env.gate.is_halted());

    // Report outcome & Ack ord-1
    env.gate
        .report_outcome("ord-1", OutcomeResult::Success, 50_000, Some(50), Some(1), vec![])
        .unwrap();
    env.gate.process_outcome_ack(&OutcomeAck {
        seq: 2,
        ts_ms: 1005,
        order_id: "ord-1".to_string(),
        governor_ok: true,
        lease_remaining_orders: 4,
        lease_remaining_wei: 900_000_000,
    });

    // Order 2
    env.nonce_snapshot.update(NONCE + 1, 50, 1_000_000_001);
    let o2 = make_order("ord-2", NONCE + 1, 100_000);
    let mut p2 = env.gate.check_and_reserve(&o2).expect("reserve ord-2");
    env.gate
        .commit_sent(&mut p2, "0x2222".to_string(), 10)
        .expect("commit ord-2");
    assert_eq!(env.gate.session_orders_count(), 2);
    assert!(!env.gate.is_halted());

    // Report outcome & Ack ord-2
    env.gate
        .report_outcome("ord-2", OutcomeResult::Success, 50_000, Some(50), Some(1), vec![])
        .unwrap();
    env.gate.process_outcome_ack(&OutcomeAck {
        seq: 3,
        ts_ms: 1010,
        order_id: "ord-2".to_string(),
        governor_ok: true,
        lease_remaining_orders: 3,
        lease_remaining_wei: 800_000_000,
    });

    // Order 3: session limit reached -> should halt immediately and refuse
    env.nonce_snapshot.update(NONCE + 2, 50, 1_000_000_002);
    let o3 = make_order("ord-3", NONCE + 2, 100_000);
    let res3 = env.gate.check_and_reserve(&o3);
    assert!(res3.is_err(), "Order 3 must be refused");
    assert_eq!(res3.unwrap_err().reason, RefusalReason::Halted);
    assert!(env.gate.is_halted(), "Gate must latch halted");
    assert_eq!(
        env.gate.halt_reason().as_deref(),
        Some("SESSION_ORDERS_LIMIT_EXCEEDED")
    );
}

#[test]
fn test_session_worst_gas_wei_limit_exceeded_halts_gate() {
    // Max 250_000 worst gas wei per session
    let env = new_gate_with_limits(None, Some(250_000), None, None);
    grant(&env.gate, 1_000_000_000, 500_000_000, 5).unwrap();
    beat(&env.gate);

    // Order 1 with 150_000 worst gas wei -> OK
    let o1 = make_order("ord-g1", NONCE, 150_000);
    let mut p1 = env.gate.check_and_reserve(&o1).expect("reserve ord-g1");
    env.gate
        .commit_sent(&mut p1, "0x1111".to_string(), 10)
        .expect("commit ord-g1");
    assert_eq!(env.gate.session_worst_gas_wei(), 150_000);
    assert!(!env.gate.is_halted());

    // Settle and ACK ord-g1 before testing the next session-cap decision.
    env.gate
        .report_outcome("ord-g1", OutcomeResult::Success, 50_000, Some(50), Some(1), vec![])
        .unwrap();
    env.gate.process_outcome_ack(&OutcomeAck {
        seq: 2,
        ts_ms: 1005,
        order_id: "ord-g1".to_string(),
        governor_ok: true,
        lease_remaining_orders: 4,
        lease_remaining_wei: 850_000_000,
    });

    // Order 2 with 150_000 -> 150_000 + 150_000 = 300_000 > 250_000 -> halts gate
    env.nonce_snapshot.update(NONCE + 1, 50, 1_000_000_001);
    let o2 = make_order("ord-g2", NONCE + 1, 150_000);
    let res2 = env.gate.check_and_reserve(&o2);
    assert!(res2.is_err(), "Order g2 must exceed cumulative worst gas wei");
    assert_eq!(res2.unwrap_err().reason, RefusalReason::Halted);
    assert!(env.gate.is_halted(), "Gate must latch halted");
    assert_eq!(
        env.gate.halt_reason().as_deref(),
        Some("SESSION_WORST_GAS_LIMIT_EXCEEDED")
    );
}

#[test]
fn test_pre_signing_signer_limits_check() {
    let env = new_gate_with_limits(None, None, Some(2_000_000), Some(1_000_000_000));

    // Within limits
    assert!(env.gate.check_signer_limits(1_500_000, 800_000_000).is_ok());
    assert!(env.gate.check_signer_limits(2_000_000, 1_000_000_000).is_ok());

    // Gas limit exceeded
    let err_gas = env.gate.check_signer_limits(2_000_001, 800_000_000);
    assert_eq!(err_gas.unwrap_err(), RefusalReason::SignerLimitExceeded);

    // Max fee per gas exceeded
    let err_fee = env.gate.check_signer_limits(1_500_000, 1_000_000_001);
    assert_eq!(err_fee.unwrap_err(), RefusalReason::SignerLimitExceeded);
}
