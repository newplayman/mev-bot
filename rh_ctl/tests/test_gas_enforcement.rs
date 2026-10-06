//! P4e-3 enforcement tests: per-order gas cap, fail-closed receipt settlement, absolute lease
//! spend cap, and NotIncluded settlement by the model (not by the caller).
//!
//! Python reference: `git show 8eef5af:tools/live/live_submitter.py` lines 118, 420-421, 1133,
//! 1535-1547, 1559 and `git show 8eef5af:tools/live/receipt_ledger.py` lines 680, 695 (see
//! `rh_ctl/src/gas_settle.rs` for the verbatim quotes).

use rh_ctl::clock::MockClock;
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
    tracker: Arc<OutcomeTracker>,
    _tmp: tempfile::TempDir,
}

fn new_gate() -> Env {
    let tmp = tempfile::tempdir().expect("tempdir");
    std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
    let clock = Arc::new(MockClock::new(1_000));
    let state_flock = StateFlock::acquire(&tmp.path().join("submitter_state.json"));
    let kill = KillFileChecker::new(tmp.path().join("LIVE_STOP"));
    let journal = Arc::new(PresendJournal::open(&tmp.path().join("presend_intent.bin")).unwrap());
    let events = Arc::new(EventsLogger::open(&tmp.path().join("events.jsonl")).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());
    let gate = Arc::new(Gate::new(
        clock,
        GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 2,
            initial_nonce: NONCE,
            executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".to_string(),
        },
        state_flock,
        kill,
        journal,
        events,
        tracker.clone(),
    ));
    Env { gate, tracker, _tmp: tmp }
}

fn grant(gate: &Gate, max_spend: u128, max_gas: u128) -> Result<LeaseAck, CtlError> {
    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-gas".to_string(),
        max_orders: 3,
        max_spend_wei: max_spend,
        max_gas_wei_per_order: max_gas,
        ttl_s: 3600,
        nonce_expected: NONCE,
    })
}

fn heartbeat(gate: &Gate) {
    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000_000_000,
        lease_id: "lease-gas".to_string(),
        lease_ttl_refreshed: false,
    });
}

fn leased_env(max_spend: u128, max_gas: u128) -> Env {
    let env = new_gate();
    grant(&env.gate, max_spend, max_gas).expect("grant lease");
    heartbeat(&env.gate);
    env
}

fn order(id: &str, worst: u128) -> CheckOrder {
    CheckOrder {
        order_id: id.to_string(),
        quote_block: 10,
        head_block: 10,
        now_unix: 0.0,
        nonce: NONCE,
        worst_case_wei: worst,
    }
}

fn spend_left(gate: &Gate) -> u128 {
    gate.create_idle_lease_ack().spend_left_wei
}

/// Reserve + commit an order so it is tracked in flight.
fn send(gate: &Gate, id: &str, worst: u128) {
    let o = order(id, worst);
    let mut permit = gate.check_and_reserve(&o).expect("check_and_reserve");
    gate.commit_sent(&mut permit, "0xaaaa".to_string(), 1).expect("commit_sent");
}

const CAP: u128 = 50_000_000_000_000; // per-order gas cap used by the item-1 tests
const SPEND: u128 = 1_000_000_000_000_000; // 1e15 <= ABSOLUTE_MAX_SPEND_WEI

// ---------------------------------------------------------------------------
// Item 1: per-order gas cap
// ---------------------------------------------------------------------------

#[test]
fn item1_order_at_cap_passes() {
    let env = leased_env(SPEND, CAP);
    let o = order("o-at-cap", CAP);
    assert!(env.gate.check_and_reserve(&o).is_ok(), "worst == cap must pass (strict `>` like Python)");
}

#[test]
fn item1_order_one_wei_over_cap_refused_and_slot_released() {
    let env = leased_env(SPEND, CAP);
    let over = order("o-over", CAP + 1);
    let refusal = env.gate.check_and_reserve(&over).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::GasPerOrderExceeded);
    assert_eq!(env.gate.refusal_count(RefusalReason::GasPerOrderExceeded), 1);
    assert_eq!(spend_left(&env.gate), SPEND, "refusal must not debit the lease");
    // in-flight slot was released: a conforming order passes right afterwards
    assert!(env.gate.check_and_reserve(&order("o-ok", CAP)).is_ok());
}

#[test]
fn item1_gas_cap_is_checked_even_when_spend_is_plentiful() {
    // spend_left (1e15) >> worst; only the per-order cap can refuse here, so the reason pins the check.
    let env = leased_env(SPEND, CAP);
    let refusal = env.gate.check_and_reserve(&order("o-big", CAP * 10)).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::GasPerOrderExceeded);
}

