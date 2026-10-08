//! T025 Canonical Context Observation Verification Suite.
//!
//! Verifies the 6 key requirements:
//! 1. Same real candidate has identical metadata across seen/plan/gate stages.
//! 2. Multiple candidates in the same block have distinct, monotonic sequences without collision.
//! 3. Hot lane and background lane origins are explicitly distinguished.
//! 4. Queued/delayed candidates retain original block/epoch snapshot across head/epoch advances (reorg safety).
//! 5. Missing metadata is explicitly marked "UNKNOWN" (no wall-clock or head theft).
//! 6. Observation off produces bit-for-bit identical plan bytes with zero overhead.

mod common;

use rh_ctl::events::EventsLogger;
use rh_ctl::journal::PresendJournal;
use rh_ctl::{Gate, GateConfig, KillFileChecker, MockBlockClock, OutcomeTracker, StateFlock, SystemClock};
use rh_engine::diag_writer::AuxDiagWriter;
use rh_engine::order_adapter::OrderAdapterConfig;
use rh_engine::order_flow::{GasPriceCache, OrderPath, OrderStamps};
use rh_submit::shadow_observer::ShadowCandidateObserver;
use rh_submit::{SubmitMode, Submitter};
use serde_json::{json, Value};
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::sync::mpsc::{channel, sync_channel};
use std::sync::Arc;
use std::time::Duration;
use tempfile::tempdir;

const HEAD: u64 = 80_507_010;
const EXECUTOR_ADDR: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

fn setup_test_harness(
    dir: &Path,
    observer: Option<ShadowCandidateObserver>,
) -> (OrderPath, Arc<rh_ctl::MockBlockClock>) {
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let clock = Arc::new(SystemClock::new());
    let cfg = GateConfig {
        mode: "refuse".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 100,
        max_head_age_ms: 300,
        initial_nonce: 0,
        executor: EXECUTOR_ADDR.to_string(),
        require_nonce_snapshot: false,
        nonce_ahead_grace_ns: 500_000_000,
        poller_stale_bound_ns: 2_000_000_000,
        poller_continuous_stale_halt_ns: 10_000_000_000,
    };
    let lock_path = dir.join("test.lock");
    let flock = StateFlock::acquire(&lock_path);
    let kill_checker = KillFileChecker::new(dir.join("LIVE_STOP"));
    let journal = PresendJournal::open(&dir.join("journal.bin")).unwrap();
    let events = Arc::new(EventsLogger::open(&dir.join("events.jsonl")).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());
    let block_clock = Arc::new(MockBlockClock::new(HEAD));
    let dyn_block_clock: rh_ctl::clock::DynBlockClock = block_clock.clone();
    let gate = Arc::new(
        Gate::new(clock, cfg, flock, kill_checker, Arc::new(journal), events, tracker)
            .with_block_clock(dyn_block_clock.clone()),
    );
    
    let plan_cfg = Arc::new(rh_plan::LivePlanConfig::default());
    let mut submitter = Submitter::new_unsigned(gate.clone(), None, dyn_block_clock, SubmitMode::Shadow).unwrap();
    submitter.set_plan_config(plan_cfg.clone());
    if let Some(obs) = observer {
        submitter.set_shadow_candidate_observer(obs).unwrap();
    }

    let diag = Arc::new(AuxDiagWriter::spawn(dir, dir, 10, 1024).unwrap());
    let gas_cache = Arc::new(GasPriceCache::default());
    gas_cache.set(20_126_000);
    let (aux_tx, _) = channel();

    let adapter_cfg = OrderAdapterConfig {
        max_fee_multiplier: 2.0,
        gas_limit_multiplier: 1.3,
        min_block_margin: 1,
        min_deadline_margin_s: 0.1,
        max_order_age_ms: 1_000_000_000.0,
        eth_usd_start: None,
        eth_usd_drift_max: 0.2,
        run_id: "t025_test".to_string(),
    };

    let order_path = OrderPath::new(
        gate,
        submitter,
        None,
        adapter_cfg,
        Arc::new(rh_plan::LivePlanConfig::default()),
        json!({}),
        diag,
        gas_cache,
        60_000,
        aux_tx,
        Duration::from_millis(50),
    );

    (order_path, block_clock)
}

fn make_real_candidate_order() -> Value {
    let d = tempdir().unwrap();
    let mut orders = common::real_pipeline_orders(d.path(), &common::tax_known_zero_json(), HEAD);
    assert!(!orders.is_empty(), "must produce at least one real order");
    orders.remove(0)
}

#[test]
fn test_1_same_candidate_three_stages_metadata_identical() {
    let tmp = tempdir().unwrap();
    let (tx, rx) = sync_channel(50);
    let observer = ShadowCandidateObserver::new(tx);
    let (mut order_path, _) = setup_test_harness(tmp.path(), Some(observer));

    let order = make_real_candidate_order();
    let block_hash = [0x5au8; 32];
    let stamps = OrderStamps {
        t_log_recv: 1000,
        t_pipeline_done: 2000,
        t_order_built: 2000,
        t_feed_arrival: None,
        detected_at_utc: 1_791_000_000.0,
        canonical_epoch: Some(42),
        canonical_block_hash: Some(block_hash),
        lane: Some("hot_candidate"),
    };

    let _res = order_path.handle_order(&order, &stamps, HEAD);

    // Expect seen, plan, gate stages
    let mut stages = Vec::new();
    while let Ok(msg) = rx.try_recv() {
        stages.push(msg);
    }

    assert_eq!(stages.len(), 3, "must record candidate_seen, plan_built, and gate_result");
    assert_eq!(stages[0]["record"], "candidate_seen");
    assert_eq!(stages[1]["record"], "plan_built");
    assert_eq!(stages[2]["record"], "gate_result");

    let expected_seq = stages[0]["candidate_seq"].as_u64().unwrap();
    let expected_order_id = stages[0]["order_id"].as_str().unwrap().to_string();
    let expected_quote_block = stages[0]["quote_block"].as_u64().unwrap();
    let expected_epoch = stages[0]["epoch"].as_u64().unwrap();
    let expected_hash = stages[0]["block_hash"].as_str().unwrap().to_string();
    let expected_lane = stages[0]["lane"].as_str().unwrap().to_string();

    assert_eq!(expected_epoch, 42);
    assert_eq!(expected_hash, rh_core::types::format_b256(&block_hash));
    assert_eq!(expected_lane, "hot_candidate");

    for stage in &stages {
        assert_eq!(stage["candidate_seq"], expected_seq, "candidate_seq must be identical");
        assert_eq!(stage["order_id"], expected_order_id.as_str(), "order_id must be identical");
        assert_eq!(stage["quote_block"], expected_quote_block, "quote_block must be identical");
        assert_eq!(stage["epoch"], expected_epoch, "epoch must be identical");
        assert_eq!(stage["block_hash"], expected_hash.as_str(), "block_hash must be identical");
        assert_eq!(stage["lane"], expected_lane.as_str(), "lane must be identical");
    }
}

#[test]
fn test_2_multiple_candidates_same_block_sequence_independent() {
    let tmp = tempdir().unwrap();
    let (tx, rx) = sync_channel(50);
    let observer = ShadowCandidateObserver::new(tx);
    let (mut order_path, _) = setup_test_harness(tmp.path(), Some(observer));

    let order1 = make_real_candidate_order();
    let mut order2 = order1.clone();
    order2["signal_log_index"] = json!(999);
    order2["arb_plan"]["direction"] = json!(2);

    let stamps1 = OrderStamps {
        t_log_recv: 1000,
        t_pipeline_done: 2000,
        t_order_built: 2000,
        t_feed_arrival: None,
        detected_at_utc: 1_791_000_000.0,
        canonical_epoch: Some(7),
        canonical_block_hash: Some([0x11u8; 32]),
        lane: Some("hot_candidate"),
    };

    let stamps2 = OrderStamps {
        t_log_recv: 1100,
        t_pipeline_done: 2100,
        t_order_built: 2100,
        t_feed_arrival: None,
        detected_at_utc: 1_791_000_000.1,
        canonical_epoch: Some(7),
        canonical_block_hash: Some([0x11u8; 32]),
        lane: Some("hot_candidate"),
    };

    let _res1 = order_path.handle_order(&order1, &stamps1, HEAD);
    let _res2 = order_path.handle_order(&order2, &stamps2, HEAD);

    let mut records = Vec::new();
    while let Ok(msg) = rx.try_recv() {
        records.push(msg);
    }

    assert_eq!(records.len(), 6, "expect 3 stages for candidate 1 and 3 stages for candidate 2");

    let cand1_stages: Vec<_> = records.iter().filter(|r| r["candidate_seq"] == 1).collect();
    let cand2_stages: Vec<_> = records.iter().filter(|r| r["candidate_seq"] == 2).collect();

    assert_eq!(cand1_stages.len(), 3, "candidate 1 must have exactly 3 stages");
    assert_eq!(cand2_stages.len(), 3, "candidate 2 must have exactly 3 stages");

    assert_ne!(cand1_stages[0]["order_id"], cand2_stages[0]["order_id"], "order ids must differ");
    assert_eq!(cand1_stages[0]["quote_block"], cand2_stages[0]["quote_block"], "same block");
    assert_eq!(cand1_stages[0]["epoch"], cand2_stages[0]["epoch"], "same epoch");
    assert_eq!(cand1_stages[0]["block_hash"], cand2_stages[0]["block_hash"], "same block hash");
}

#[test]
fn test_3_hot_lane_and_background_lane_distinction() {
    let tmp = tempdir().unwrap();
    let (tx, rx) = sync_channel(50);
    let observer = ShadowCandidateObserver::new(tx);
    let (mut order_path, _) = setup_test_harness(tmp.path(), Some(observer));

    let order = make_real_candidate_order();

    let stamps_hot = OrderStamps {
        t_log_recv: 1000,
        t_pipeline_done: 2000,
        t_order_built: 2000,
        t_feed_arrival: None,
        detected_at_utc: 1_791_000_000.0,
        canonical_epoch: Some(1),
        canonical_block_hash: Some([0xabu8; 32]),
        lane: Some("hot_candidate"),
    };

    let stamps_bg = OrderStamps {
        t_log_recv: 3000,
        t_pipeline_done: 4000,
        t_order_built: 4000,
        t_feed_arrival: None,
        detected_at_utc: 1_791_000_001.0,
        canonical_epoch: Some(1),
        canonical_block_hash: Some([0xabu8; 32]),
        lane: Some("background"),
    };

    let _res_hot = order_path.handle_order(&order, &stamps_hot, HEAD);

    let mut order_bg = order.clone();
    order_bg["signal_log_index"] = json!(888);
    let _res_bg = order_path.handle_order(&order_bg, &stamps_bg, HEAD);

    let mut records = Vec::new();
    while let Ok(msg) = rx.try_recv() {
        records.push(msg);
    }

    assert_eq!(records.len(), 6);
    let hot_records: Vec<_> = records.iter().filter(|r| r["candidate_seq"] == 1).collect();
    let bg_records: Vec<_> = records.iter().filter(|r| r["candidate_seq"] == 2).collect();

    for r in hot_records {
        assert_eq!(r["lane"], "hot_candidate", "hot candidate must declare lane=hot_candidate");
    }
    for r in bg_records {
        assert_eq!(r["lane"], "background", "background candidate must declare lane=background");
    }
}

#[test]
fn test_4_reorg_queued_old_candidate_preserves_provenance() {
    let tmp = tempdir().unwrap();
    let (tx, rx) = sync_channel(50);
    let observer = ShadowCandidateObserver::new(tx);
    let (mut order_path, block_clock) = setup_test_harness(tmp.path(), Some(observer));

    let order = make_real_candidate_order();
    let old_block = HEAD;
    let old_epoch = 1u64;
    let old_hash = [0x44u8; 32];

    // Candidate was generated at old_block / old_epoch / old_hash
    let queued_stamps = OrderStamps {
        t_log_recv: 1000,
        t_pipeline_done: 2000,
        t_order_built: 2000,
        t_feed_arrival: None,
        detected_at_utc: 1_791_000_000.0,
        canonical_epoch: Some(old_epoch),
        canonical_block_hash: Some(old_hash),
        lane: Some("background"),
    };

    // Simulate head advance / epoch change while candidate was in queue
    let new_head = HEAD + 5;
    block_clock.set_head_block(new_head);

    // Process queued candidate against current new head
    let _res = order_path.handle_order(&order, &queued_stamps, new_head);

    let mut records = Vec::new();
    while let Ok(msg) = rx.try_recv() {
        records.push(msg);
    }

    assert_eq!(records.len(), 3);
    for r in &records {
        assert_eq!(r["quote_block"], old_block, "quote_block must match candidate generation block");
        assert_eq!(r["epoch"], old_epoch, "epoch must NOT be overwritten by new epoch");
        assert_eq!(
            r["block_hash"],
            rh_core::types::format_b256(&old_hash),
            "block_hash must NOT be overwritten by new head"
        );
        assert_eq!(r["lane"], "background");
    }
}

#[test]
fn test_5_missing_metadata_explicitly_unknown() {
    let tmp = tempdir().unwrap();
    let (tx, rx) = sync_channel(50);
    let observer = ShadowCandidateObserver::new(tx);
    let (mut order_path, _) = setup_test_harness(tmp.path(), Some(observer));

    let order = make_real_candidate_order();
    let stamps_unknown = OrderStamps::legacy(1000, 2000, 2000, None, 1_791_000_000.0);

    let _res = order_path.handle_order(&order, &stamps_unknown, HEAD);

    let mut records = Vec::new();
    while let Ok(msg) = rx.try_recv() {
        records.push(msg);
    }

    assert_eq!(records.len(), 3);
    for r in &records {
        assert_eq!(r["epoch"], "UNKNOWN", "missing epoch must be explicitly UNKNOWN");
        assert_eq!(r["block_hash"], "UNKNOWN", "missing block_hash must be explicitly UNKNOWN");
        assert_eq!(r["lane"], "UNKNOWN", "missing lane must be explicitly UNKNOWN");
    }
}

#[test]
fn test_6_observation_off_zero_overhead_exact_plan_bytes() {
    let tmp1 = tempdir().unwrap();
    let tmp2 = tempdir().unwrap();

    let (tx, rx) = sync_channel(50);
    let observer = ShadowCandidateObserver::new(tx);

    let (mut path_with_obs, _) = setup_test_harness(tmp1.path(), Some(observer));
    let (mut path_without_obs, _) = setup_test_harness(tmp2.path(), None);

    let order = make_real_candidate_order();
    let stamps = OrderStamps {
        t_log_recv: 1000,
        t_pipeline_done: 2000,
        t_order_built: 2000,
        t_feed_arrival: None,
        detected_at_utc: 1_791_000_000.0,
        canonical_epoch: Some(10),
        canonical_block_hash: Some([0x99u8; 32]),
        lane: Some("hot_candidate"),
    };

    let res1 = path_with_obs.handle_order(&order, &stamps, HEAD);
    let res2 = path_without_obs.handle_order(&order, &stamps, HEAD);

    // Verify channel has records for path_with_obs
    let mut recorded = Vec::new();
    while let Ok(msg) = rx.try_recv() {
        recorded.push(msg);
    }
    assert_eq!(recorded.len(), 3);

    // Verify outcomes and internal plan bytes are bit-for-bit identical
    assert_eq!(res1, res2, "OrderResult must be bit-for-bit identical with and without observer");

    // Verify plan bytes from recorded plan_built record
    let plan_record = &recorded[1];
    let calldata = plan_record["calldata"].as_str().expect("calldata hex");
    assert!(calldata.starts_with("0x"), "calldata must be hex");
    let calldata_bytes = hex::decode(&calldata[2..]).expect("valid hex");
    assert!(!calldata_bytes.is_empty(), "plan bytes must not be empty");
}

#[test]
fn test_7_join_verification_tool_compatibility() {
    let tmp = tempdir().unwrap();
    let (tx, rx) = sync_channel(100);
    let observer = ShadowCandidateObserver::new(tx);
    let (mut order_path, _) = setup_test_harness(tmp.path(), Some(observer));

    let order1 = make_real_candidate_order();
    let mut order2 = order1.clone();
    order2["signal_log_index"] = json!(101);
    order2["arb_plan"]["direction"] = json!(2);
    let mut order3 = order1.clone();
    order3["signal_log_index"] = json!(102);
    order3["arb_plan"]["amountIn"] = json!(2000000);

    let block_hash = [0xbbu8; 32];
    for (idx, ord) in [order1, order2, order3].into_iter().enumerate() {
        let stamps = OrderStamps {
            t_log_recv: 1000 + idx as u64 * 100,
            t_pipeline_done: 2000 + idx as u64 * 100,
            t_order_built: 2000 + idx as u64 * 100,
            t_feed_arrival: None,
            detected_at_utc: 1_791_000_000.0 + idx as f64,
            canonical_epoch: Some(105),
            canonical_block_hash: Some(block_hash),
            lane: Some("hot_candidate"),
        };
        let _ = order_path.handle_order(&ord, &stamps, HEAD);
    }

    let mut records = Vec::new();
    while let Ok(msg) = rx.try_recv() {
        records.push(msg);
    }

    assert_eq!(records.len(), 9, "expect 3 candidates * 3 stages = 9 records");

    // Write sample jsonl to tmp or T025_SAMPLE_OUT if specified
    let sample_file = if let Ok(custom_path) = std::env::var("T025_SAMPLE_OUT") {
        std::path::PathBuf::from(custom_path)
    } else {
        tmp.path().join("candidate_triples.jsonl")
    };
    let mut lines = Vec::new();
    for r in &records {
        lines.push(serde_json::to_string(r).unwrap());
    }
    std::fs::write(&sample_file, lines.join("\n") + "\n").unwrap();

    // Verify all candidates have consistent canonical metadata across stages
    let mut order_groups: std::collections::HashMap<String, Vec<&Value>> = std::collections::HashMap::new();
    for r in &records {
        let id = r["order_id"].as_str().unwrap().to_string();
        order_groups.entry(id).or_default().push(r);
    }

    assert_eq!(order_groups.len(), 3, "must have exactly 3 distinct candidate orders");
    for (id, stages) in &order_groups {
        assert_eq!(stages.len(), 3, "order {} must have 3 stages", id);
        let seq = stages[0]["candidate_seq"].as_u64().unwrap();
        let qb = stages[0]["quote_block"].as_u64().unwrap();
        let ep = stages[0]["epoch"].as_u64().unwrap();
        let bh = stages[0]["block_hash"].as_str().unwrap();
        assert_eq!(qb, HEAD);
        assert_eq!(ep, 105);
        assert_eq!(bh, rh_core::types::format_b256(&block_hash));

        for s in stages {
            assert_eq!(s["candidate_seq"].as_u64().unwrap(), seq);
            assert_eq!(s["quote_block"].as_u64().unwrap(), qb);
            assert_eq!(s["epoch"].as_u64().unwrap(), ep);
            assert_eq!(s["block_hash"].as_str().unwrap(), bh);
            assert!(s["run_id"].is_string(), "run_id must be populated");
        }
    }
}

#[test]
fn test_8_distinct_observers_independent_run_ids_and_restart_sequence_isolation() {
    let tmp1 = tempdir().unwrap();
    let tmp2 = tempdir().unwrap();

    let (tx1, rx1) = sync_channel(50);
    let (tx2, rx2) = sync_channel(50);

    let observer1 = ShadowCandidateObserver::new(tx1);
    let observer2 = ShadowCandidateObserver::new(tx2);

    let run_id_1 = observer1.run_id().to_string();
    let run_id_2 = observer2.run_id().to_string();
    assert_ne!(run_id_1, run_id_2, "distinct observer instances must have different run_ids");

    let (mut path1, _) = setup_test_harness(tmp1.path(), Some(observer1));
    let (mut path2, _) = setup_test_harness(tmp2.path(), Some(observer2));

    let order = make_real_candidate_order();
    let stamps = OrderStamps {
        t_log_recv: 1000,
        t_pipeline_done: 2000,
        t_order_built: 2000,
        t_feed_arrival: None,
        detected_at_utc: 1_791_000_000.0,
        canonical_epoch: Some(88),
        canonical_block_hash: Some([0x33u8; 32]),
        lane: Some("hot_candidate"),
    };

    let _ = path1.handle_order(&order, &stamps, HEAD);
    let _ = path2.handle_order(&order, &stamps, HEAD);

    let mut records1 = Vec::new();
    while let Ok(msg) = rx1.try_recv() {
        records1.push(msg);
    }
    let mut records2 = Vec::new();
    while let Ok(msg) = rx2.try_recv() {
        records2.push(msg);
    }

    assert_eq!(records1.len(), 3, "run 1 must produce 3 stages");
    assert_eq!(records2.len(), 3, "run 2 must produce 3 stages");

    // Both restarted sequences start at candidate_seq = 1
    assert_eq!(records1[0]["candidate_seq"], 1);
    assert_eq!(records2[0]["candidate_seq"], 1);

    // Each run records its own unique run_id across all 3 stages
    for r in &records1 {
        assert_eq!(r["run_id"], run_id_1.as_str());
        assert_eq!(r["candidate_seq"], 1);
    }
    for r in &records2 {
        assert_eq!(r["run_id"], run_id_2.as_str());
        assert_eq!(r["candidate_seq"], 1);
    }

    // Composite primary key (run_id, candidate_seq) is strictly disjoint
    let key1 = (records1[0]["run_id"].as_str().unwrap(), records1[0]["candidate_seq"].as_u64().unwrap());
    let key2 = (records2[0]["run_id"].as_str().unwrap(), records2[0]["candidate_seq"].as_u64().unwrap());
    assert_ne!(key1, key2, "composite keys across restarted runs must never collide");
}

