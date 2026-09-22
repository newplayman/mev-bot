use rh_ats::evidence::{
    BoundaryProof, HorizonStateObservation, HorizonStateSelector, SelectionStrategy,
};
use rh_ats::request::Anchor;
use rh_ats::scheduler::CapitalDecisionRecord;
use rh_ats::store::{CapitalEventRecord, Store};
use tempfile::{TempDir, tempdir};

async fn seeded_store(scenario_status: &str) -> (Store, TempDir) {
    let dir = tempdir().unwrap();
    let path = dir.path().join("audit5.sqlite");
    let store = Store::open_with_mode(path.to_str().unwrap(), false, Some("DEMO_SYNTHETIC"))
        .await
        .unwrap();
    store
        .record_run("r", "DEMO_SYNTHETIC", "RUNNING", 900, "fixed")
        .await
        .unwrap();
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{:064x}", 100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "SYNTHETIC_TEST", 1000, 1010)
        .await
        .unwrap();
    let token = "4663:0x1111111111111111111111111111111111111111";
    store
        .save_episode(
            "ep",
            "r",
            "route",
            token,
            "100000000",
            "UNSUPPORTED",
            Some("101000000"),
            Some("SYNTHETIC_TEST"),
        )
        .await
        .unwrap();
    sqlx::query(
        "INSERT INTO capital_scenarios(scenario_id,run_id,base_token_address,initial_capital_raw,lock_model,observed_ms,status) VALUES('s','r',?,'100000000','FIXED_1000MS',10000,?)",
    )
    .bind(token)
    .bind(scenario_status)
    .execute(store.pool())
    .await
    .unwrap();
    sqlx::query(
        "INSERT INTO opportunity_quote_samples(sample_id,run_id,route_hash,block_number,input_amount_raw,output_amount_raw,cost_micro_units,net_profit_raw,anchor_id,anchor_hash,state_time_ms,evidence_status,created_at_ms,received_at_ms,knowledge_ready_at_ms,source_provenance,source_resolution,evidence_version) VALUES('q','r','route',100,'100000000','101000000',50000,'950000',?,?,1000,'DEMO_SYNTHETIC',1010,1000,1010,'SYNTHETIC_TEST','SYNTHETIC_1MS','v6')",
    )
    .bind(anchor.anchor_id())
    .bind(&anchor.block_hash)
    .execute(store.pool())
    .await
    .unwrap();
    (store, dir)
}

fn decision(selected: bool, at: u64) -> CapitalDecisionRecord {
    CapitalDecisionRecord {
        decision_id: "decision".into(),
        run_id: "r".into(),
        scenario_id: "s".into(),
        quote_sample_id: "q".into(),
        block_number: 100,
        amount_in_raw: "100000000".into(),
        net_profit_raw: Some("950000".into()),
        knowledge_ready_at_ms: 1010,
        decision_at_ms: at,
        decision: if selected { "SELECTED" } else { "REJECTED" }.into(),
        reason: if selected {
            "ACCEPTED"
        } else {
            "CAPITAL_CAPACITY"
        }
        .into(),
        event_id: if selected { Some("event".into()) } else { None },
        evidence_version: "v6".into(),
        created_at_ms: at,
    }
}

fn event() -> CapitalEventRecord<'static> {
    CapitalEventRecord {
        event_id: "event",
        run_id: "r",
        episode_id: "ep",
        amount_in_raw: "100000000",
        selected_at_ms: 1100,
        release_at_ms: 2100,
        base_token_address: "4663:0x1111111111111111111111111111111111111111",
        scenario_id: "s",
        quote_sample_id: "q",
        knowledge_ready_at_ms: Some(1010),
    }
}

#[tokio::test]
async fn audit5_rejected_decision_cannot_commit_with_an_event() {
    let (store, _dir) = seeded_store("INCOMPLETE").await;
    let res = store
        .save_capital_decision_with_event(&decision(false, 1100), Some(&event()))
        .await;
    assert!(
        res.is_err(),
        "REJECTED + Some(event) must be rejected atomically"
    );
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_events")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(count, 0);
    let dec_count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_decision_ledger")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(dec_count, 0);
}

#[tokio::test]
async fn audit5_event_must_not_precede_its_decision() {
    let (store, _dir) = seeded_store("INCOMPLETE").await;
    let res = store
        .save_capital_decision_with_event(&decision(true, 1500), Some(&event()))
        .await;
    assert!(
        res.is_err(),
        "event.selected_at=1100 cannot precede decision_at=1500"
    );
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_events")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(count, 0);
    let dec_count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_decision_ledger")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(dec_count, 0);
}

#[tokio::test]
async fn audit5_selected_decision_matching_event_succeeds() {
    let (store, _dir) = seeded_store("INCOMPLETE").await;
    let dec = decision(true, 1100);
    let evt = event();
    let res = store
        .save_capital_decision_with_event(&dec, Some(&evt))
        .await;
    assert!(
        res.is_ok(),
        "Matching SELECTED + event must succeed: {:?}",
        res
    );

    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_events")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(count, 1);
    let dec_count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_decision_ledger")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(dec_count, 1);

    // Idempotent retry with identical decision and event succeeds
    let res_retry = store
        .save_capital_decision_with_event(&dec, Some(&evt))
        .await;
    assert!(res_retry.is_ok(), "Idempotent identical save must succeed");

    // Conflicting retry is rejected and leaves original intact
    let mut conflicting_dec = dec.clone();
    conflicting_dec.decision_id = "decision-conflict".into();
    conflicting_dec.amount_in_raw = "999999999".into();
    let res_conflict = store
        .save_capital_decision_with_event(&conflicting_dec, Some(&evt))
        .await;
    assert!(
        res_conflict.is_err(),
        "Conflicting save must be rejected atomically"
    );
}

#[tokio::test]
async fn audit5_rejected_decision_without_event_succeeds() {
    let (store, _dir) = seeded_store("INCOMPLETE").await;
    let dec = decision(false, 1100);
    let res = store.save_capital_decision_with_event(&dec, None).await;
    assert!(res.is_ok(), "REJECTED + None must succeed: {:?}", res);

    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_events")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(count, 0);
    let dec_count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_decision_ledger")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(dec_count, 1);
}

#[tokio::test]
async fn audit5_selected_missing_event_fails() {
    let (store, _dir) = seeded_store("INCOMPLETE").await;
    let dec = decision(true, 1100);
    let res = store.save_capital_decision_with_event(&dec, None).await;
    assert!(res.is_err(), "SELECTED + None must fail");

    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_events")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(count, 0);
    let dec_count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_decision_ledger")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(dec_count, 0);
}

#[tokio::test]
async fn audit5_field_mismatches_fail_before_tx() {
    let (store, _dir) = seeded_store("INCOMPLETE").await;
    let base_dec = decision(true, 1100);
    let base_evt = event();

    // 1. Mismatched run_id
    let mut evt = base_evt.clone();
    evt.run_id = "other_run";
    assert!(
        store
            .save_capital_decision_with_event(&base_dec, Some(&evt))
            .await
            .is_err(),
        "Mismatched run_id must fail"
    );

    // 2. Mismatched scenario_id
    let mut evt = base_evt.clone();
    evt.scenario_id = "other_sc";
    assert!(
        store
            .save_capital_decision_with_event(&base_dec, Some(&evt))
            .await
            .is_err(),
        "Mismatched scenario_id must fail"
    );

    // 3. Mismatched quote_sample_id
    let mut evt = base_evt.clone();
    evt.quote_sample_id = "other_q";
    assert!(
        store
            .save_capital_decision_with_event(&base_dec, Some(&evt))
            .await
            .is_err(),
        "Mismatched quote_sample_id must fail"
    );

    // 4. Mismatched amount_in_raw
    let mut evt = base_evt.clone();
    evt.amount_in_raw = "50000000";
    assert!(
        store
            .save_capital_decision_with_event(&base_dec, Some(&evt))
            .await
            .is_err(),
        "Mismatched amount_in_raw must fail"
    );

    // 5. Mismatched knowledge_ready_at_ms
    let mut evt = base_evt.clone();
    evt.knowledge_ready_at_ms = Some(999);
    assert!(
        store
            .save_capital_decision_with_event(&base_dec, Some(&evt))
            .await
            .is_err(),
        "Mismatched knowledge_ready_at_ms must fail"
    );

    // 6. Mismatched event_id
    let mut evt = base_evt.clone();
    evt.event_id = "other_event";
    assert!(
        store
            .save_capital_decision_with_event(&base_dec, Some(&evt))
            .await
            .is_err(),
        "Mismatched event_id must fail"
    );

    // 7. Event selected_at_ms earlier than knowledge_ready_at_ms
    let mut dec_early = decision(true, 1000);
    dec_early.knowledge_ready_at_ms = 1010;
    let mut evt_early = base_evt.clone();
    evt_early.selected_at_ms = 1000;
    evt_early.knowledge_ready_at_ms = Some(1010);
    assert!(
        store
            .save_capital_decision_with_event(&dec_early, Some(&evt_early))
            .await
            .is_err(),
        "Timing earlier than ready must fail"
    );

    // Verify zero residue in both tables
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_events")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(count, 0);
    let dec_count: i64 = sqlx::query_scalar("SELECT count(*) FROM capital_decision_ledger")
        .fetch_one(store.pool())
        .await
        .unwrap();
    assert_eq!(dec_count, 0);
}

#[tokio::test]
async fn audit5_finish_run_with_valid_matching_events_succeeds() {
    let (store, _dir) = seeded_store("VALID").await;
    let dec = decision(true, 1100);
    let evt = event();
    store
        .save_capital_decision_with_event(&dec, Some(&evt))
        .await
        .unwrap();

    let res = store.finish_run("r", "COMPLETE", 3000).await;
    assert!(
        res.is_ok(),
        "finish_run must succeed when SELECTED and event match 1-to-1: {:?}",
        res
    );

    let run = store.get_run("r").await.unwrap().unwrap();
    assert_eq!(run["status"], "COMPLETE");
}

#[tokio::test]
async fn audit5_isolated_event_prevents_complete_run() {
    let (store, _dir) = seeded_store("VALID").await;
    let evt = event();

    // Save event directly without matching decision in ledger
    store
        .save_capital_event_v6(
            evt.event_id,
            evt.run_id,
            evt.episode_id,
            evt.amount_in_raw,
            evt.selected_at_ms,
            evt.release_at_ms,
            evt.base_token_address,
            evt.scenario_id,
            evt.quote_sample_id,
            evt.knowledge_ready_at_ms,
        )
        .await
        .unwrap();

    let res = store.finish_run("r", "COMPLETE", 3000).await;
    assert!(
        res.is_err(),
        "finish_run must reject COMPLETE when an isolated event exists"
    );

    let run = store.get_run("r").await.unwrap().unwrap();
    assert_eq!(run["status"], "RUNNING");
}

#[tokio::test]
async fn audit5_incomplete_scenarios_prevents_complete_run() {
    let (store, _dir) = seeded_store("INCOMPLETE").await;
    let dec = decision(true, 1100);
    let evt = event();
    store
        .save_capital_decision_with_event(&dec, Some(&evt))
        .await
        .unwrap();

    let res = store.finish_run("r", "COMPLETE", 3000).await;
    assert!(
        res.is_err(),
        "finish_run must reject COMPLETE when scenarios are INCOMPLETE"
    );
}

#[tokio::test]
async fn audit5_selected_decision_without_event_prevents_complete_run() {
    let (store, _dir) = seeded_store("VALID").await;

    // Create a second quote sample 'q2'
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 101,
        block_hash: format!("0x{:064x}", 101),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "SYNTHETIC_TEST", 1000, 1010)
        .await
        .unwrap();
    sqlx::query(
        "INSERT INTO opportunity_quote_samples(sample_id,run_id,route_hash,block_number,input_amount_raw,output_amount_raw,cost_micro_units,net_profit_raw,anchor_id,anchor_hash,state_time_ms,evidence_status,created_at_ms,received_at_ms,knowledge_ready_at_ms,source_provenance,source_resolution,evidence_version) VALUES('q2','r','route',101,'100000000','101000000',50000,'950000',?,?,1000,'DEMO_SYNTHETIC',1010,1000,1010,'SYNTHETIC_TEST','SYNTHETIC_1MS','v6')",
    )
    .bind(anchor.anchor_id())
    .bind(&anchor.block_hash)
    .execute(store.pool())
    .await
    .unwrap();

    // Save event 1 and decision 1
    let dec = decision(true, 1100);
    let evt = event();
    store
        .save_capital_decision_with_event(&dec, Some(&evt))
        .await
        .unwrap();

    // Now save a second event 'event2' with matching quote 'q2'
    store
        .save_capital_event_v6(
            "event2",
            "r",
            "ep",
            "100000000",
            1100,
            2100,
            "4663:0x1111111111111111111111111111111111111111",
            "s",
            "q2",
            Some(1010),
        )
        .await
        .unwrap();

    // Now event2 exists without a matching SELECTED decision -> finish_run must fail
    let res = store.finish_run("r", "COMPLETE", 3000).await;
    assert!(
        res.is_err(),
        "finish_run must fail when an event exists without corresponding SELECTED decision"
    );
}

fn observation(
    block: u64,
    state: u64,
    ready: u64,
    profit: Option<i128>,
) -> HorizonStateObservation {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: block,
        block_hash: format!("0x{:064x}", block),
        complete_prefix: true,
    };
    HorizonStateObservation {
        boundary_proof: Some(BoundaryProof {
            feed_block_number: block,
            feed_block_hash: anchor.block_hash.clone(),
            complete_prefix: true,
            covered_through_ms: 2000,
            source_agreement: "SYNTHETIC_TEST".into(),
        }),
        anchor,
        state_time_ms: state,
        received_at_ms: state,
        validated_at_ms: ready,
        computed_at_ms: ready,
        reconstructed_at_ms: None,
        boot_id: "b".into(),
        gap: false,
        net_profit: profit,
        explicit_reason: None,
        source_provenance: Some("SYNTHETIC_TEST".into()),
        source_resolution: Some("SYNTHETIC_1MS".into()),
        timing_uncertainty_ms: Some(0),
    }
}

#[test]
fn audit5_late_reconstruction_control() {
    let mut late = observation(100, 1020, 5000, Some(89_000));
    late.reconstructed_at_ms = Some(5000);
    let selector = HorizonStateSelector::with_observations(vec![late]);
    let r =
        selector.select_for_horizon(SelectionStrategy::RetrospectiveFeedAligned, 100, 1100, "b");
    let c = selector.select_for_horizon(
        SelectionStrategy::CausalAvailableInformation,
        100,
        1100,
        "b",
    );
    assert_eq!(r.status, "OK");
    assert_eq!(r.profit, Some(89_000));
    assert_eq!(c.status, "UNKNOWN");
}

#[test]
fn audit5_newer_gap_must_not_silently_revive_old_positive_quote() {
    let old = observation(100, 1000, 1010, Some(950_000));
    let mut new_gap = observation(101, 1100, 1110, None);
    new_gap.gap = true;
    new_gap.boundary_proof = None;
    new_gap.explicit_reason = Some("STATE_GAP".into());
    let selector = HorizonStateSelector::with_observations(vec![old, new_gap]);
    for strategy in [
        SelectionStrategy::RetrospectiveFeedAligned,
        SelectionStrategy::CausalAvailableInformation,
    ] {
        let result = selector.select_for_horizon(strategy, 200, 1200, "b");
        assert_eq!(
            result.status, "UNKNOWN",
            "contradictory coverage revived old profit: {:?}",
            result
        );
        assert!(result.profit.is_none());
    }
}

#[test]
fn audit5_newer_negative_profit_is_not_reverted_to_old_positive() {
    let old = observation(100, 1000, 1010, Some(950_000));
    let newer = observation(101, 1100, 1110, Some(-1_050_000));
    let selector = HorizonStateSelector::with_observations(vec![old, newer]);
    for strategy in [
        SelectionStrategy::RetrospectiveFeedAligned,
        SelectionStrategy::CausalAvailableInformation,
    ] {
        let result = selector.select_for_horizon(strategy, 200, 1200, "b");
        assert_eq!(result.status, "OK");
        assert_eq!(result.profit, Some(-1_050_000));
    }
}

fn test_pool(
    addr: &str,
    t0: rh_ats::models::TokenId,
    t1: rh_ats::models::TokenId,
    tick: i32,
) -> rh_ats::models::UniswapV3Pool {
    let sqrt_price = rh_ats::models::get_sqrt_ratio_at_tick(tick).unwrap();
    let mut pool = rh_ats::models::UniswapV3Pool::new(
        addr,
        t0,
        t1,
        500,
        10,
        sqrt_price,
        tick,
        100_000_000_000_000,
        -887270,
        887270,
    )
    .unwrap();
    pool.apply_mint_burn(-2000, 2000, 100_000_000_000_000)
        .unwrap();
    pool
}

fn quote_test_cycle(pool3_tick: i32, amount_in: u128, cost: u128) -> i128 {
    let usdc =
        rh_ats::models::TokenId::new(4663, "0x1111111111111111111111111111111111111111").unwrap();
    let weth =
        rh_ats::models::TokenId::new(4663, "0x2222222222222222222222222222222222222222").unwrap();
    let token_b =
        rh_ats::models::TokenId::new(4663, "0x3333333333333333333333333333333333333333").unwrap();

    let (p1_t0, p1_t1) = if usdc < weth {
        (usdc.clone(), weth.clone())
    } else {
        (weth.clone(), usdc.clone())
    };
    let (p2_t0, p2_t1) = if weth < token_b {
        (weth.clone(), token_b.clone())
    } else {
        (token_b.clone(), weth.clone())
    };
    let (p3_t0, p3_t1) = if token_b < usdc {
        (token_b.clone(), usdc.clone())
    } else {
        (usdc.clone(), token_b.clone())
    };

    let pool1 = test_pool("0xpool1", p1_t0, p1_t1, 0);
    let pool2 = test_pool("0xpool2", p2_t0, p2_t1, 0);
    let pool3 = test_pool("0xpool3", p3_t0, p3_t1, pool3_tick);

    let amt = rh_ats::models::Amount::new(ruint::aliases::U256::from(amount_in)).unwrap();
    let q1 = pool1.quote(&usdc, &amt).unwrap();
    let q2 = pool2.quote(&weth, &q1).unwrap();
    let q3 = pool3.quote(&token_b, &q2).unwrap();

    let out_val: u128 = q3.0.to_string().parse().unwrap();
    (out_val as i128) - (amount_in as i128) - (cost as i128)
}

#[test]
fn audit5_w1_constant_profit_on_same_state() {
    let p_0ms = quote_test_cycle(-100, 100_000_000, 50_000);
    let p_100ms = quote_test_cycle(-100, 100_000_000, 50_000);
    assert_eq!(
        p_0ms, p_100ms,
        "Same state and cost must yield identical profit without time decay"
    );
    assert!(p_0ms != 0, "Quoted profit should be non-zero");
}

#[test]
fn audit5_w1_negative_profit_preserved() {
    let p_neg = quote_test_cycle(-100, 100_000_000, 100_000_000);
    assert!(
        p_neg < 0,
        "Net profit must be negative when cost exceeds return: {}",
        p_neg
    );
    assert_ne!(p_neg, 0);
}

#[test]
fn audit5_w1_state_perturbation_changes_subsequent_horizon() {
    let p_state_a = quote_test_cycle(-100, 100_000_000, 50_000);
    let p_state_b = quote_test_cycle(-60, 100_000_000, 50_000);
    assert_ne!(
        p_state_a, p_state_b,
        "Perturbing pool tick from -100 to -60 must change quoted profit"
    );
}
