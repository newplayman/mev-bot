//! T032 Fault Harness: Pipeline Dedup Crash Recovery Invariant & Baseline Gap
//!
//! Covers:
//! 1. In-process dedup confirmation: within the same process, Local2DedupTicket is recorded and suppresses duplicate signals.
//! 2. Baseline Gap Reproduction: across simulated crash / restart (new Pipeline instance),
//!    the in-memory dedup table `local2_last_quoted` is lost (empty), allowing double-send.
//! 3. Candidate Safety Contract Assertion on Baseline 721: executing the post-patch requirement
//!    that committed dedup tickets MUST survive restart FAILS on 721 baseline, confirming the gap.

use rh_replay::config::Config;
use rh_replay::compare::Local2DedupTicket;
use rh_replay::pipeline::Pipeline;
use rh_replay::types::{PairPersistenceTable, RuntimeWatchlist, TaxCache};
use std::panic::AssertUnwindSafe;

fn load_test_watchlist() -> RuntimeWatchlist {
    let mut json: serde_json::Value =
        serde_json::from_str(include_str!("fixtures/test_watchlist.json"))
            .expect("parse fixture test_watchlist.json");
    let b = &mut json["pools"]["0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"];
    b["is_v3"] = false.into();
    b["venue"] = "uniswap_v2".into();
    b["fee_bps"] = 30.0.into();
    RuntimeWatchlist::from_exported(serde_json::from_value(json).unwrap()).unwrap()
}

fn make_pipeline<'a>(cfg: &'a Config, wl: &'a RuntimeWatchlist) -> Pipeline<'a> {
    Pipeline::new(
        cfg,
        wl,
        None,
        TaxCache::default(),
        PairPersistenceTable::default(),
        None,
    )
}

/// Baseline Gap Reproduction (Anti-pattern in 721):
/// Proves that in 721 baseline, `local2_last_quoted` is pure in-memory state.
/// When the process restarts (a new Pipeline instance is initialized),
/// previously committed dedup tickets are lost, resulting in double-send risk.
#[test]
fn test_baseline_dedup_lost_on_simulated_crash_restart() {
    let cfg = Config::default();
    let wl = load_test_watchlist();

    let mut p1 = make_pipeline(&cfg, &wl);

    let ticket = Local2DedupTicket {
        dk: ("WETH".to_string(), "USDC".to_string(), 100),
        fingerprint: "fp_hash_state_block100_v1".to_string(),
        block: 100,
    };

    // Step 1: In instance 1, record order sent
    p1.record_local2_order_sent(ticket.clone());

    // Step 2: In instance 1, dedup ticket is committed in memory
    assert!(
        p1.local2_ticket_is_committed(&ticket),
        "In instance 1, ticket must be committed in memory"
    );

    // Step 3: Simulate process crash and restart by initializing instance 2
    let p2 = make_pipeline(&cfg, &wl);

    // Step 4: 721 Baseline Gap Evidence:
    // Instance 2 has an empty local2_last_quoted table because 721 lacks WAL persistence & recovery!
    let committed_after_restart = p2.local2_ticket_is_committed(&ticket);
    assert!(
        !committed_after_restart,
        "721 Baseline Gap Evidence: committed dedup ticket is LOST after simulated process restart!"
    );
}

/// Candidate Safety Contract Invariant Assertion on 721 Baseline:
/// The formal int6.1 safety contract requires that across process restarts,
/// all previously committed or presend dedup tickets must be restored from durable WAL,
/// and duplicate signals must be blocked.
/// This test executes that assertion against 721 baseline and proves that it FAILS.
#[test]
fn test_candidate_dedup_persistence_invariant_fails_on_721_baseline() {
    let cfg = Config::default();
    let wl = load_test_watchlist();

    let mut p1 = make_pipeline(&cfg, &wl);

    let ticket = Local2DedupTicket {
        dk: ("WBTC".to_string(), "USDT".to_string(), 200),
        fingerprint: "fp_hash_state_block200_v1".to_string(),
        block: 200,
    };

    p1.record_local2_order_sent(ticket.clone());
    assert!(p1.local2_ticket_is_committed(&ticket));

    // Simulate crash restart
    let p2 = make_pipeline(&cfg, &wl);

    // Formal candidate safety invariant:
    // A restarted pipeline MUST retain or restore committed dedup tickets from WAL.
    let safety_check = std::panic::catch_unwind(AssertUnwindSafe(|| {
        assert!(
            p2.local2_ticket_is_committed(&ticket),
            "FORMAL_CANDIDATE_SAFETY_INVARIANT_VIOLATION: \
             Pipeline failed to restore committed dedup ticket from durable journal upon restart! \
             Double-send hazard active for pair {:?}, block {}",
            ticket.dk,
            ticket.block
        );
    }));

    // In 721 baseline, this safety assertion MUST FAIL / PANIC.
    assert!(
        safety_check.is_err(),
        "Expected candidate dedup persistence safety invariant to FAIL on 721 baseline!"
    );
}
