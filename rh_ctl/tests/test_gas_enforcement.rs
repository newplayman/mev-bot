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
use rh_ctl::gas_settle::ABSOLUTE_MAX_SPEND_WEI;
use rh_ctl::gate::{CheckOrder, Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::tracker::OutcomeTracker;
use rh_ctl::types::*;
use rh_ctl::Clock;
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
        clock.clone(),
        GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 2,
            max_head_age_ms: 300,
            initial_nonce: NONCE,
            executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".to_string(),
            require_nonce_snapshot: true,
            nonce_ahead_grace_ns: 0,
            poller_stale_bound_ns: 0,
            poller_continuous_stale_halt_ns: 0,
        },
        state_flock,
        kill,
        journal,
        events,
        tracker.clone(),
    ));
    let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        NONCE,
        0,
        clock.monotonic_now_ns(),
    ));
    gate.set_nonce_snapshot(snapshot);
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
        lease_id: Some("lease-gas".to_string()),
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
        now_unix: 1.0,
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

// ---------------------------------------------------------------------------
// Item 2: actual > worst must halt (fail-closed), no saturating refund
// ---------------------------------------------------------------------------

#[test]
fn item2_actual_exceeds_worst_halts_and_keeps_order_in_flight() {
    let env = leased_env(SPEND, CAP);
    send(&env.gate, "o-1", CAP);
    let after_send = spend_left(&env.gate);
    assert_eq!(after_send, SPEND - CAP);

    let res = env.gate.report_outcome("o-1", OutcomeResult::Success, CAP + 1, Some(11), Some(1), vec![]);
    match res {
        Err(CtlError::SettlementHalt(r)) => assert!(r.contains("actual cost exceeds worst"), "reason={r}"),
        other => panic!("expected SettlementHalt, got {other:?}"),
    }
    assert!(env.gate.is_halted(), "gate must be halted");
    assert!(env.gate.halt_reason().unwrap().contains("malformed_receipt"));
    assert!(env.tracker.is_in_flight(), "order stays in flight (Python raises before in_flight = None)");
    assert_eq!(spend_left(&env.gate), after_send, "no refund booked on a malformed receipt");
}

#[test]
fn item2_actual_equal_worst_is_accepted_with_zero_refund() {
    let env = leased_env(SPEND, CAP);
    send(&env.gate, "o-1", CAP);
    let out = env
        .gate
        .report_outcome("o-1", OutcomeResult::Revert, CAP, Some(11), Some(0), vec![])
        .expect("settle")
        .expect("outcome");
    assert_eq!(out.gas_spent_wei, CAP);
    assert!(!env.gate.is_halted());
    assert_eq!(spend_left(&env.gate), SPEND - CAP);
}

#[test]
fn item2_receipt_outcome_with_zero_gas_halts() {
    // Python live_submitter.py:1535-1537: `if gas_u <= 0 or eff_p <= 0:` -> _halt("malformed_receipt")
    let env = leased_env(SPEND, CAP);
    send(&env.gate, "o-1", CAP);
    let res = env.gate.report_outcome("o-1", OutcomeResult::Success, 0, Some(11), Some(1), vec![]);
    assert!(matches!(res, Err(CtlError::SettlementHalt(_))), "got {res:?}");
    assert!(env.gate.is_halted());
    assert!(env.tracker.is_in_flight());
}

#[test]
fn item2_valid_receipt_refunds_difference() {
    let env = leased_env(SPEND, CAP);
    send(&env.gate, "o-1", CAP);
    let out = env
        .gate
        .report_outcome("o-1", OutcomeResult::Success, CAP / 4, Some(11), Some(1), vec![])
        .unwrap()
        .unwrap();
    assert_eq!(out.gas_spent_wei, CAP / 4);
    assert_eq!(spend_left(&env.gate), SPEND - CAP / 4);
}

#[test]
fn item2_tracker_level_error_leaves_slot_untouched() {
    let t = OutcomeTracker::new();
    t.track_sent(rh_ctl::tracker::InFlightOrder {
        order_id: "o".into(),
        lease_id: "l".into(),
        nonce: 1,
        worst_case_wei: 1000,
        sent_at_monotonic_ns: 0,
        tx_hash: "0x1".into(),
    });
    let r = t.report_outcome(1, 1, "o", OutcomeResult::Success, 1001, None, None, vec![]);
    assert!(r.is_err());
    assert!(t.is_in_flight());
    let ok = t.report_outcome(2, 2, "o", OutcomeResult::Success, 1000, None, None, vec![]);
    assert!(ok.unwrap().is_some());
    assert!(!t.is_in_flight());
}

// ---------------------------------------------------------------------------
// Item 3: absolute lease spend cap
// ---------------------------------------------------------------------------

#[test]
fn item3_absolute_cap_value_matches_python() {
    // Python live_submitter.py:118 `ABSOLUTE_MAX_SPEND_WEI = 10**16`
    assert_eq!(ABSOLUTE_MAX_SPEND_WEI, 10u128.pow(16));
}

#[test]
fn item3_lease_at_absolute_cap_is_granted() {
    let env = new_gate();
    assert!(grant(&env.gate, ABSOLUTE_MAX_SPEND_WEI, CAP).is_ok());
    heartbeat(&env.gate);
    assert_eq!(spend_left(&env.gate), ABSOLUTE_MAX_SPEND_WEI);
}

#[test]
fn item3_lease_above_absolute_cap_refused_and_no_lease_activated() {
    let env = new_gate();
    let res = grant(&env.gate, ABSOLUTE_MAX_SPEND_WEI + 1, CAP);
    assert!(matches!(res, Err(CtlError::LeaseRefused(_))), "got {res:?}");
    heartbeat(&env.gate);
    let refusal = env.gate.check_and_reserve(&order("o", 1)).unwrap_err();
    assert_eq!(refusal.reason, RefusalReason::NoValidLease);
}

#[test]
fn item3_literal_values_around_python_cap_1e16() {
    // Literal wei values (not derived from the Rust constant) so a wrong constant is caught.
    let env = new_gate();
    assert!(matches!(grant(&env.gate, 10_000_000_000_000_001, CAP), Err(CtlError::LeaseRefused(_))));
    assert!(matches!(grant(&env.gate, 1_000_000_000_000_000_000, CAP), Err(CtlError::LeaseRefused(_))));
    assert!(grant(&env.gate, 10_000_000_000_000_000, CAP).is_ok());
}

#[test]
fn item3_zero_spend_and_zero_gas_cap_refused() {
    let env = new_gate();
    assert!(matches!(grant(&env.gate, 0, CAP), Err(CtlError::LeaseRefused(_))));
    assert!(matches!(grant(&env.gate, SPEND, 0), Err(CtlError::LeaseRefused(_))));
}

#[test]
fn item3_refused_regrant_does_not_disturb_active_lease() {
    let env = leased_env(SPEND, CAP);
    let before = spend_left(&env.gate);
    assert!(grant(&env.gate, ABSOLUTE_MAX_SPEND_WEI * 100, CAP).is_err());
    assert_eq!(spend_left(&env.gate), before);
}


// ---------------------------------------------------------------------------
// Item 4: NotIncluded gas comes from the settlement model, not the caller
// ---------------------------------------------------------------------------

#[test]
fn item4_not_included_with_caller_zero_does_not_refund_the_lease() {
    let env = leased_env(SPEND, CAP);
    let before = spend_left(&env.gate);
    send(&env.gate, "o1", 5_000);
    let after_send = spend_left(&env.gate);
    assert_eq!(after_send, before - 5_000);
    let out = env
        .gate
        .report_outcome("o1", OutcomeResult::NotIncluded, 0, None, None, vec![])
        .expect("not_included settles")
        .expect("outcome");
    assert_eq!(out.gas_spent_wei, 5_000, "booked gas must be the worst case, not the caller's 0");
    assert_eq!(spend_left(&env.gate), after_send, "no refund for a no-receipt outcome");
}

#[test]
fn item4_not_included_ignores_any_caller_value() {
    for reported in [0u128, 1, 4_999, 5_000, 999_999_999] {
        let env = leased_env(SPEND, CAP);
        send(&env.gate, "o1", 5_000);
        let after_send = spend_left(&env.gate);
        let out = env
            .gate
            .report_outcome("o1", OutcomeResult::NotIncluded, reported, None, None, vec![])
            .expect("settles")
            .expect("outcome");
        assert_eq!(out.gas_spent_wei, 5_000, "reported={reported}");
        assert_eq!(spend_left(&env.gate), after_send, "reported={reported}");
        assert!(!env.gate.is_halted(), "reported={reported}: no-receipt outcome never halts on caller gas");
    }
}

#[test]
fn item4_receipt_outcome_still_uses_reported_gas() {
    let env = leased_env(SPEND, CAP);
    send(&env.gate, "o1", 5_000);
    let after_send = spend_left(&env.gate);
    let out = env
        .gate
        .report_outcome("o1", OutcomeResult::Success, 2_000, Some(1), Some(1), vec![])
        .unwrap()
        .unwrap();
    assert_eq!(out.gas_spent_wei, 2_000);
    assert_eq!(spend_left(&env.gate), after_send + 3_000);
}
