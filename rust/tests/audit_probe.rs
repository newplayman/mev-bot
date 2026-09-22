use rh_ats::evidence::{
    BoundaryProof, HorizonStateObservation, HorizonStateSelector, Knowledge, SelectionStrategy,
    build_dual_curves,
};
use rh_ats::models::{Amount, TokenId, UniswapV3Pool, get_sqrt_ratio_at_tick};
use rh_ats::request::Anchor;
use rh_ats::store::{OpportunityObservationEvidence, Store};
use sha2::{Digest, Sha256};
use sqlx::sqlite::SqliteConnectOptions;
use sqlx::{Row, SqlitePool};
use std::str::FromStr;
use tempfile::tempdir;

fn h(n: u64) -> String {
    format!("0x{:064x}", n)
}

// =========================================================================
// PROBE F1.1:
// Late reconstruction sample: state_time=1020, target=1100, reconstructed=5000
// Under RetrospectiveFeedAligned (R), permits reconstruction after target -> OK (89_000)
// Under CausalAvailableInformation (C), ready > target -> UNKNOWN / FUTURE_KNOWLEDGE
// =========================================================================
#[tokio::test]
async fn probe_f1_1_late_reconstruction_distinguishes_r_and_c() {
    let a = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    let base = Knowledge {
        anchor: a.clone(),
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1000,
        boot_id: "b1".into(),
        gap: false,
    };

    let proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: a.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 2000,
        source_agreement: "DEMO_SYNTHETIC_REPLAY".into(),
    };

    let mut selector = HorizonStateSelector::new();
    selector.add_observation(HorizonStateObservation {
        anchor: a.clone(),
        state_time_ms: 1020,
        received_at_ms: 1020,
        validated_at_ms: 4000,
        computed_at_ms: 5000,
        reconstructed_at_ms: Some(5000),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: Some(proof),
        net_profit: Some(89_000),
        explicit_reason: None,
        source_provenance: Some("DEMO_SYNTHETIC_REPLAY".into()),
        source_resolution: Some("DEMO_SYNTHETIC_REPLAY".into()),
        timing_uncertainty_ms: None,
    });

    let direct_rep = build_dual_curves("ep-f11-direct", &base, 1000, &selector);
    let direct_rp = direct_rep
        .r_curve
        .iter()
        .find(|p| p.horizon_ms == 100)
        .unwrap();
    let direct_cp = direct_rep
        .c_curve
        .iter()
        .find(|p| p.horizon_ms == 100)
        .unwrap();

    assert_eq!(direct_rp.status, "OK");
    assert_eq!(direct_rp.profit_raw.as_deref(), Some("89000"));
    assert_eq!(direct_rp.value, Some(0.089));
    assert_eq!(direct_rp.target_time_ms, Some(1100));
    assert_eq!(direct_rp.actual_state_time_ms, Some(1020));
    assert_eq!(direct_rp.knowledge_ready_ms, Some(5000));
    assert_eq!(direct_rp.reconstructed_at_ms, Some(5000));

    assert_eq!(direct_cp.status, "UNKNOWN");
    assert_eq!(direct_cp.reason.as_deref(), Some("FUTURE_KNOWLEDGE"));
    assert!(direct_cp.profit_raw.is_none());
    assert!(direct_cp.value.is_none());
}

// =========================================================================
// PROBE F1.2:
// Causal ready origin probe: c_t0 origin is max(recv, val, comp).
// Target = c_t0 + h. Candidate ready <= target is OK; ready > target is FUTURE_KNOWLEDGE.
// =========================================================================
#[test]
fn probe_f1_2_causal_ready_origin_and_target_alignment() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    // C origin = max(1000, 1100, 1200) = 1200
    let base = Knowledge {
        anchor: anchor.clone(),
        received_at_ms: 1000,
        validated_at_ms: 1100,
        computed_at_ms: 1200,
        boot_id: "boot-f12".into(),
        gap: false,
    };

    let proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: anchor.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 2000,
        source_agreement: "DEMO".into(),
    };

    let mut selector = HorizonStateSelector::new();
    selector.add_observation(HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1100,
        computed_at_ms: 1200, // ready = 1200
        reconstructed_at_ms: Some(1200),
        boot_id: "boot-f12".into(),
        gap: false,
        boundary_proof: Some(proof),
        net_profit: Some(55_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    let report = build_dual_curves("ep-f12", &base, 1000, &selector);
    // At h = 50: target = 1200 + 50 = 1250 >= ready (1200) -> OK
    let c_50 = report.c_curve.iter().find(|p| p.horizon_ms == 50).unwrap();
    assert_eq!(c_50.status, "OK");
    assert_eq!(c_50.target_time_ms, Some(1250));
    assert_eq!(c_50.profit_raw.as_deref(), Some("55000"));
}

// =========================================================================
// PROBE F3.1:
// Horizon State Selector prefix invariance:
// Adding future observations must not change past selected results.
// =========================================================================
#[test]
fn probe_f3_1_prefix_invariance() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    let proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: anchor.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "DEMO".into(),
    };

    let obs_initial = HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1000,
        reconstructed_at_ms: Some(1000),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: Some(proof),
        net_profit: Some(42_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    };

    let mut selector = HorizonStateSelector::with_observations(vec![obs_initial]);
    let before_r =
        selector.select_for_horizon(SelectionStrategy::RetrospectiveFeedAligned, 0, 1000, "b1");
    let before_c =
        selector.select_for_horizon(SelectionStrategy::CausalAvailableInformation, 0, 1000, "b1");

    // Add future observations
    for fut_time in [1100, 1200, 2000, 5000] {
        let fut_proof = BoundaryProof {
            feed_block_number: 100 + fut_time,
            feed_block_hash: h(100 + fut_time),
            complete_prefix: true,
            covered_through_ms: fut_time,
            source_agreement: "DEMO".into(),
        };
        selector.add_observation(HorizonStateObservation {
            anchor: Anchor {
                chain_id: 4663,
                block_number: 100 + fut_time,
                block_hash: h(100 + fut_time),
                complete_prefix: true,
            },
            state_time_ms: fut_time,
            received_at_ms: fut_time,
            validated_at_ms: fut_time,
            computed_at_ms: fut_time,
            reconstructed_at_ms: Some(fut_time),
            boot_id: "b1".into(),
            gap: false,
            boundary_proof: Some(fut_proof),
            net_profit: Some(999_999),
            explicit_reason: None,
            source_provenance: Some("DEMO".into()),
            source_resolution: Some("DEMO".into()),
            timing_uncertainty_ms: None,
        });
    }

    let after_r =
        selector.select_for_horizon(SelectionStrategy::RetrospectiveFeedAligned, 0, 1000, "b1");
    let after_c =
        selector.select_for_horizon(SelectionStrategy::CausalAvailableInformation, 0, 1000, "b1");

    assert_eq!(before_r.status, after_r.status);
    assert_eq!(before_r.profit, after_r.profit);
    assert_eq!(before_c.status, after_c.status);
    assert_eq!(before_c.profit, after_c.profit);
}

// =========================================================================
// PROBE F3.2:
// Boundary proof validation:
// Valid proof allows R late reconstruction.
// Corrupted / missing proof marks R UNKNOWN / BOUNDARY_UNPROVEN or INVALID_ANCHOR.
// =========================================================================
#[test]
fn probe_f3_2_boundary_proof_validation() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };

    // Valid proof
    let valid_proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "DEMO".into(),
    };
    assert!(valid_proof.validate(&anchor, 1000, 1000).is_ok());

    // Mismatched block number in proof
    let bad_block_proof = BoundaryProof {
        feed_block_number: 99,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "DEMO".into(),
    };
    assert!(bad_block_proof.validate(&anchor, 1000, 1000).is_err());

    // Covered through < state_time
    let uncovered_proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 999, // < 1000
        source_agreement: "DEMO".into(),
    };
    assert!(uncovered_proof.validate(&anchor, 1000, 1000).is_err());
}

// =========================================================================
// COUNTEREXAMPLE 1:
// Horizon label present, state=target+1, ready<=target, profit positive
// => Selector candidates ALWAYS require state_time_ms <= target_time_ms.
// Neither R nor C can be OK.
// =========================================================================
#[test]
fn test_counterexample_1_future_state_rejected_even_if_ready_le_target() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    let proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 1001,
        source_agreement: "DEMO".into(),
    };

    // Candidate has state_time = 1001 > target (1000), but ready = 999 <= target (1000)
    let obs = HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1001, // Future state!
        received_at_ms: 990,
        validated_at_ms: 995,
        computed_at_ms: 999, // ready <= target
        reconstructed_at_ms: Some(999),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: Some(proof),
        net_profit: Some(150_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    };

    let selector = HorizonStateSelector::with_observations(vec![obs]);
    let r_pt =
        selector.select_for_horizon(SelectionStrategy::RetrospectiveFeedAligned, 0, 1000, "b1");
    let c_pt =
        selector.select_for_horizon(SelectionStrategy::CausalAvailableInformation, 0, 1000, "b1");

    assert_ne!(
        r_pt.status, "OK",
        "R must not be OK when state_time > target"
    );
    assert_ne!(
        c_pt.status, "OK",
        "C must not be OK when state_time > target"
    );
    assert!(r_pt.profit.is_none());
    assert!(c_pt.profit.is_none());
}

// =========================================================================
// COUNTEREXAMPLE 2:
// Boundary proof missing/invalid with valid anchor and ready<=target => C UNKNOWN.
// =========================================================================
#[test]
fn test_counterexample_2_boundary_proof_missing_or_invalid_c_unknown() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };

    // Case 2a: Missing boundary proof
    let obs_no_proof = HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1000,
        reconstructed_at_ms: Some(1000),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: None, // Missing proof!
        net_profit: Some(80_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    };

    let sel_no_proof = HorizonStateSelector::with_observations(vec![obs_no_proof]);
    let c_pt_no_proof = sel_no_proof.select_for_horizon(
        SelectionStrategy::CausalAvailableInformation,
        0,
        1000,
        "b1",
    );
    assert_eq!(c_pt_no_proof.status, "UNKNOWN");
    assert_eq!(c_pt_no_proof.reason.as_deref(), Some("BOUNDARY_UNPROVEN"));
    assert!(c_pt_no_proof.profit.is_none());

    // Case 2b: Invalid boundary proof (hash mismatch)
    let bad_proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(9999), // Mismatched hash!
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "DEMO".into(),
    };
    let obs_bad_proof = HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1000,
        reconstructed_at_ms: Some(1000),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: Some(bad_proof),
        net_profit: Some(80_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    };
    let sel_bad_proof = HorizonStateSelector::with_observations(vec![obs_bad_proof]);
    let c_pt_bad_proof = sel_bad_proof.select_for_horizon(
        SelectionStrategy::CausalAvailableInformation,
        0,
        1000,
        "b1",
    );
    assert_eq!(c_pt_bad_proof.status, "UNKNOWN");
    assert_eq!(
        c_pt_bad_proof.reason.as_deref(),
        Some("BOUNDARY_HASH_MISMATCH")
    );
    assert!(c_pt_bad_proof.profit.is_none());
}

// =========================================================================
// COUNTEREXAMPLE 3:
// state<=target, reconstructed>target, full proof => R OK; proof removed => R UNKNOWN.
// =========================================================================
#[test]
fn test_counterexample_3_state_le_target_reconstructed_gt_target_r_proof() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    let proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "DEMO".into(),
    };

    // Full proof with late reconstruction
    let obs_with_proof = HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000, // <= target 1000
        received_at_ms: 1000,
        validated_at_ms: 3000,
        computed_at_ms: 4000, // > target 1000
        reconstructed_at_ms: Some(4000),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: Some(proof),
        net_profit: Some(77_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    };
    let sel_with_proof = HorizonStateSelector::with_observations(vec![obs_with_proof]);
    let r_ok = sel_with_proof.select_for_horizon(
        SelectionStrategy::RetrospectiveFeedAligned,
        0,
        1000,
        "b1",
    );
    assert_eq!(r_ok.status, "OK");
    assert_eq!(r_ok.profit, Some(77_000));
    assert_eq!(r_ok.reconstructed_at_ms, Some(4000));

    // Proof removed
    let mut obs_no_proof = sel_with_proof.observations()[0].clone();
    obs_no_proof.boundary_proof = None;
    let sel_no_proof = HorizonStateSelector::with_observations(vec![obs_no_proof]);
    let r_unknown =
        sel_no_proof.select_for_horizon(SelectionStrategy::RetrospectiveFeedAligned, 0, 1000, "b1");
    assert_eq!(r_unknown.status, "UNKNOWN");
    assert_eq!(r_unknown.reason.as_deref(), Some("BOUNDARY_UNPROVEN"));
    assert!(r_unknown.profit.is_none());
}

// =========================================================================
// COUNTEREXAMPLE 4:
// C ready==target OK, ready>target UNKNOWN.
// =========================================================================
#[test]
fn test_counterexample_4_c_ready_eq_target_ok_ready_gt_target_unknown() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    let proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "DEMO".into(),
    };

    // Ready == target (1000 == 1000)
    let obs_eq = HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1000,
        reconstructed_at_ms: Some(1000),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: Some(proof.clone()),
        net_profit: Some(60_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    };
    let sel_eq = HorizonStateSelector::with_observations(vec![obs_eq]);
    let c_eq =
        sel_eq.select_for_horizon(SelectionStrategy::CausalAvailableInformation, 0, 1000, "b1");
    assert_eq!(c_eq.status, "OK");
    assert_eq!(c_eq.profit, Some(60_000));

    // Ready > target (1001 > 1000)
    let obs_gt = HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1001,
        reconstructed_at_ms: Some(1001),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: Some(proof),
        net_profit: Some(60_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    };
    let sel_gt = HorizonStateSelector::with_observations(vec![obs_gt]);
    let c_gt =
        sel_gt.select_for_horizon(SelectionStrategy::CausalAvailableInformation, 0, 1000, "b1");
    assert_eq!(c_gt.status, "UNKNOWN");
    assert_eq!(c_gt.reason.as_deref(), Some("FUTURE_KNOWLEDGE"));
    assert!(c_gt.profit.is_none());
}

// =========================================================================
// COUNTEREXAMPLE 5:
// R persistence keeps true ready/reconstructed; never clamp.
// =========================================================================
#[tokio::test]
async fn test_counterexample_5_r_persistence_keeps_true_ready_never_clamps() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_r_persistence.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO", 1000, 1000)
        .await
        .unwrap();
    store
        .record_run("run-clamp-test", "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();
    store
        .save_episode(
            "ep-clamp",
            "run-clamp-test",
            "0xroute",
            "0xbase",
            "1000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    // R curve point: target = 1000, actual_state = 1000, received = 1000, ready = 3500, reconstructed = 3500
    let proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: anchor.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 3500,
        source_agreement: "DEMO".into(),
    };
    store
        .save_curve_point_v6(
            "ep-clamp",
            "R",
            0,
            "OK",
            None,
            None,
            "DEMO",
            Some("50000"),
            Some("50000"),
            Some(&anchor.anchor_id()),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(3500), // TRUE READY > TARGET
            Some(3500), // TRUE RECONSTRUCTED
            None,
            Some("DEMO"),
            Some("boot-1"),
            Some(&proof),
        )
        .await
        .unwrap();

    let curves = store
        .get_curves("ep-clamp", None, None, None)
        .await
        .unwrap();
    let r_pt = curves
        .iter()
        .find(|c| c["view"].as_str() == Some("R") && c["horizon_ms"].as_u64() == Some(0))
        .unwrap();

    assert_eq!(r_pt["target_time_ms"].as_u64(), Some(1000));
    assert_eq!(r_pt["actual_state_time_ms"].as_u64(), Some(1000));
    assert_eq!(r_pt["received_at_ms"].as_u64(), Some(1000));
    assert_eq!(
        r_pt["knowledge_ready_at_ms"].as_u64(),
        Some(3500),
        "knowledge_ready_at_ms must be preserved as 3500 and NEVER clamped to target 1000"
    );
    assert_eq!(
        r_pt["reconstructed_at_ms"].as_u64(),
        Some(3500),
        "reconstructed_at_ms must be preserved as 3500 and NEVER clamped to target 1000"
    );
}

// =========================================================================
// COUNTEREXAMPLE 6:
// append future observation => previous target unchanged, including former horizon-bypass case.
// =========================================================================
#[test]
fn test_counterexample_6_append_future_observation_preserves_past_target() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    let proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "DEMO".into(),
    };

    let obs_past = HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1000,
        reconstructed_at_ms: Some(1000),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: Some(proof),
        net_profit: Some(30_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    };

    let mut selector = HorizonStateSelector::with_observations(vec![obs_past]);
    let initial_result =
        selector.select_for_horizon(SelectionStrategy::RetrospectiveFeedAligned, 0, 1000, "b1");

    // Append observation with state_time = 1001 (formerly could cause bypass if horizon matched)
    let proof_fut = BoundaryProof {
        feed_block_number: 101,
        feed_block_hash: h(101),
        complete_prefix: true,
        covered_through_ms: 1001,
        source_agreement: "DEMO".into(),
    };
    selector.add_observation(HorizonStateObservation {
        anchor: Anchor {
            chain_id: 4663,
            block_number: 101,
            block_hash: h(101),
            complete_prefix: true,
        },
        state_time_ms: 1001,
        received_at_ms: 1001,
        validated_at_ms: 1001,
        computed_at_ms: 1001,
        reconstructed_at_ms: Some(1001),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: Some(proof_fut),
        net_profit: Some(999_999),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    let reevaluated_result =
        selector.select_for_horizon(SelectionStrategy::RetrospectiveFeedAligned, 0, 1000, "b1");
    assert_eq!(initial_result.status, reevaluated_result.status);
    assert_eq!(initial_result.profit, reevaluated_result.profit);
    assert_eq!(
        initial_result.actual_state_time_ms,
        reevaluated_result.actual_state_time_ms
    );
}

// =========================================================================
// COUNTEREXAMPLE 7:
// changing pool tick/reserve changes profit.
// =========================================================================
#[test]
fn test_counterexample_7_changing_pool_tick_reserve_changes_profit() {
    let usdc = TokenId::new(4663, "0x1111111111111111111111111111111111111111").unwrap();
    let weth = TokenId::new(4663, "0x2222222222222222222222222222222222222222").unwrap();

    let amount_in = Amount(ruint::aliases::U256::from(100_000_000u64)); // 100 USDC

    // Pool A: tick = 0
    let p_sqrt_a = get_sqrt_ratio_at_tick(0).unwrap();
    let mut pool_a = UniswapV3Pool::new(
        "0xpoolA",
        usdc.clone(),
        weth.clone(),
        500,
        10,
        p_sqrt_a,
        0,
        100_000_000_000_000,
        -887270,
        887270,
    )
    .unwrap();
    pool_a
        .apply_mint_burn(-2000, 2000, 100_000_000_000_000)
        .unwrap();
    let quote_a = pool_a.quote(&usdc, &amount_in).unwrap();

    // Pool B: tick = 100 (different price)
    let p_sqrt_b = get_sqrt_ratio_at_tick(100).unwrap();
    let mut pool_b = UniswapV3Pool::new(
        "0xpoolB",
        usdc.clone(),
        weth.clone(),
        500,
        10,
        p_sqrt_b,
        100,
        100_000_000_000_000,
        -887270,
        887270,
    )
    .unwrap();
    pool_b
        .apply_mint_burn(-2000, 2000, 100_000_000_000_000)
        .unwrap();
    let quote_b = pool_b.quote(&usdc, &amount_in).unwrap();

    assert_ne!(
        quote_a.0, quote_b.0,
        "Changing pool tick/reserve must change quote calculation"
    );
}

// =========================================================================
// COUNTEREXAMPLE 8:
// API/DB keep all independent timestamps and honest source fields.
// =========================================================================
#[tokio::test]
async fn test_counterexample_8_api_and_db_keep_all_independent_timestamps() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_independent_timestamps.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO", 1000, 1000)
        .await
        .unwrap();
    store
        .record_run("run-ts-test", "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();
    store
        .save_episode(
            "ep-ts",
            "run-ts-test",
            "0xroute",
            "0xbase",
            "1000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    // Store point with 5 distinct timestamps:
    // target = 1050, actual_state = 1000, received = 1010, knowledge_ready = 1030, reconstructed = 1040
    let proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: anchor.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 1050,
        source_agreement: "DEMO".into(),
    };
    store
        .save_curve_point_v6(
            "ep-ts",
            "C",
            50,
            "OK",
            None,
            None,
            "DEMO",
            Some("50000"),
            Some("50000"),
            Some(&anchor.anchor_id()),
            Some(1050),
            Some(1000),
            Some(1010),
            Some(1030),
            Some(1040),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("boot-ts"),
            Some(&proof),
        )
        .await
        .unwrap();

    let curves = store.get_curves("ep-ts", None, None, None).await.unwrap();
    let pt = &curves[0];

    assert_eq!(pt["target_time_ms"].as_u64(), Some(1050));
    assert_eq!(pt["actual_state_time_ms"].as_u64(), Some(1000));
    assert_eq!(pt["received_at_ms"].as_u64(), Some(1010));
    assert_eq!(pt["knowledge_ready_at_ms"].as_u64(), Some(1030));
    assert_eq!(pt["reconstructed_at_ms"].as_u64(), Some(1040));
    assert_eq!(pt["source_resolution"].as_str(), Some("12ms_BLOCK_TICK"));
    assert_eq!(pt["source_provenance"].as_str(), Some("DEMO"));
}

// =========================================================================
// COUNTEREXAMPLE 9:
// v5 populated -> v6 preserves records (genuine SQLx migration regression).
// =========================================================================
#[tokio::test]
async fn test_counterexample_9_v5_populated_to_v6_preserves_all_records() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("migration_v5_to_v6.sqlite");

    let opts = SqliteConnectOptions::from_str(db_path.to_str().unwrap())
        .unwrap()
        .create_if_missing(true)
        .busy_timeout(std::time::Duration::from_secs(10));
    let pool = SqlitePool::connect_with(opts).await.unwrap();

    // 1. Genuine SQLx migration 0001..0005 setup
    let mig_dir = temp.path().join("migrations");
    std::fs::create_dir_all(&mig_dir).unwrap();
    for file in [
        "0001_initial.sql",
        "0002_curve_point_anchors.sql",
        "0003_opportunity_windows_and_mode.sql",
        "0004_opportunity_quote_samples.sql",
        "0005_lifecycle_scenarios_and_evidence_integrity.sql",
    ] {
        std::fs::copy(format!("migrations/{file}"), mig_dir.join(file)).unwrap();
    }

    // Verify committed 0005 SHA-256 frozen at d737e7c0331d2794fb7896d12548aa4e195fff3a44a353c511c030b1ecf87160
    let m5_bytes =
        std::fs::read("migrations/0005_lifecycle_scenarios_and_evidence_integrity.sql").unwrap();
    let m5_sha = hex::encode(Sha256::digest(&m5_bytes));
    assert_eq!(
        m5_sha,
        "d737e7c0331d2794fb7896d12548aa4e195fff3a44a353c511c030b1ecf87160"
    );

    // Apply migrations 0001..0005 using genuine full SQLx Migrator (creates _sqlx_migrations with real checksums)
    let migrator_v5 = sqlx::migrate::Migrator::new(mig_dir.clone()).await.unwrap();
    migrator_v5.run(&pool).await.unwrap();

    // 2. Populate v5 database with canonical test rows
    sqlx::query(
        "INSERT INTO runs (run_id, data_kind, status, started_at_ms, config_hash)
         VALUES ('run-v5', 'DEMO_SYNTHETIC', 'RUNNING', 1000, 'cfg-v5')",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms)
         VALUES ('anc-v5', 4663, 100, '0xhashv5', 'DEMO', 1, 1000, 1000)",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO episodes (episode_id, run_id, route_hash, base_token_address, amount_in_raw, evidence_grade)
         VALUES ('ep-v5', 'run-v5', '0xroutev5', '0xbasev5', '1000000', 'A')",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO capital_scenarios (scenario_id, run_id, base_token_address, initial_capital_raw, lock_model, observed_ms, status)
         VALUES ('sc-v5', 'run-v5', '0xbasev5', '1000000', 'FIXED_MS', 1000, 'VALID')",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, scenario_only, base_token_address, scenario_id)
         VALUES ('ev-v5', 'run-v5', 'ep-v5', '1000000', 1000, 2000, 1, '0xbasev5', 'sc-v5')",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO opportunity_windows (window_id, run_id, route_hash, window_seq, start_block, end_block, status, first_seen_at_ms, last_seen_at_ms, sample_count)
         VALUES ('win-v5', 'run-v5', '0xroutev5', 1, 100, 100, 'OPEN', 1000, 1000, 1)",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO opportunity_quote_samples (sample_id, window_id, run_id, route_hash, block_number, input_amount_raw, output_amount_raw, anchor_id, anchor_hash, state_time_ms, evidence_status, created_at_ms)
         VALUES ('qs-v5', 'win-v5', 'run-v5', '0xroutev5', 100, '1000000', '1050000', 'anc-v5', '0xhashv5', 1000, 'DEMO_SYNTHETIC', 1000)",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, target_time_ms, actual_state_time_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_resolution)
         VALUES ('ep-v5', 'R', 0, 'OK', NULL, '50000', '50000', 1000, 1000, 1000, 'anc-v5', 'boot-v5', 'DEMO')",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO opportunity_observation_ledger (run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest)
         VALUES ('run-v5', '0xroutev5', 100, 1000, 'POSITIVE', 'digest-v5')",
    )
    .execute(&pool)
    .await
    .unwrap();

    // 3. Snapshot every relevant row/payload/ID/hash before migration 0006
    let snap_run = sqlx::query(
        "SELECT run_id, data_kind, status, started_at_ms, config_hash FROM runs WHERE run_id = 'run-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    let snap_obs = sqlx::query(
        "SELECT run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest FROM opportunity_observation_ledger WHERE run_id = 'run-v5' AND block_number = 100",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    let snap_anc = sqlx::query(
        "SELECT anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix FROM state_anchors WHERE anchor_id = 'anc-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    let snap_ep = sqlx::query(
        "SELECT episode_id, run_id, route_hash, base_token_address, amount_in_raw, evidence_grade FROM episodes WHERE episode_id = 'ep-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    let snap_sc = sqlx::query(
        "SELECT scenario_id, run_id, base_token_address, initial_capital_raw, lock_model, observed_ms, status FROM capital_scenarios WHERE scenario_id = 'sc-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    let snap_ev = sqlx::query(
        "SELECT event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, scenario_only, base_token_address, scenario_id FROM capital_events WHERE event_id = 'ev-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    let snap_win = sqlx::query(
        "SELECT window_id, run_id, route_hash, window_seq, start_block, end_block, status FROM opportunity_windows WHERE window_id = 'win-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    let snap_qs = sqlx::query(
        "SELECT sample_id, window_id, run_id, route_hash, block_number, input_amount_raw, output_amount_raw, anchor_id, anchor_hash FROM opportunity_quote_samples WHERE sample_id = 'qs-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    let snap_cp = sqlx::query(
        "SELECT episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, target_time_ms, actual_state_time_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_resolution FROM curve_points WHERE episode_id = 'ep-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();

    // 4. Run genuine full migrator applying 0006
    std::fs::copy(
        "migrations/0006_view_aware_curves_and_source_evidence_integrity.sql",
        mig_dir.join("0006_view_aware_curves_and_source_evidence_integrity.sql"),
    )
    .unwrap();

    let migrator_v6 = sqlx::migrate::Migrator::new(mig_dir).await.unwrap();
    migrator_v6.run(&pool).await.unwrap();

    // 5. Compare preservation against snapshot: verify exact row/payload/ID/hash equality
    let cur_run = sqlx::query(
        "SELECT run_id, data_kind, status, started_at_ms, config_hash FROM runs WHERE run_id = 'run-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(
        snap_run.get::<String, _>("run_id"),
        cur_run.get::<String, _>("run_id")
    );
    assert_eq!(
        snap_run.get::<String, _>("config_hash"),
        cur_run.get::<String, _>("config_hash")
    );

    let cur_anc = sqlx::query(
        "SELECT anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix FROM state_anchors WHERE anchor_id = 'anc-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(
        snap_anc.get::<String, _>("anchor_id"),
        cur_anc.get::<String, _>("anchor_id")
    );
    assert_eq!(
        snap_anc.get::<String, _>("block_hash"),
        cur_anc.get::<String, _>("block_hash")
    );

    let cur_ep = sqlx::query(
        "SELECT episode_id, run_id, route_hash, base_token_address, amount_in_raw, evidence_grade FROM episodes WHERE episode_id = 'ep-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(
        snap_ep.get::<String, _>("episode_id"),
        cur_ep.get::<String, _>("episode_id")
    );
    assert_eq!(
        snap_ep.get::<String, _>("amount_in_raw"),
        cur_ep.get::<String, _>("amount_in_raw")
    );

    let cur_sc = sqlx::query(
        "SELECT scenario_id, run_id, base_token_address, initial_capital_raw, lock_model, observed_ms, status FROM capital_scenarios WHERE scenario_id = 'sc-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(
        snap_sc.get::<String, _>("scenario_id"),
        cur_sc.get::<String, _>("scenario_id")
    );

    let cur_ev = sqlx::query(
        "SELECT event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, scenario_only, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version FROM capital_events WHERE event_id = 'ev-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(
        snap_ev.get::<String, _>("event_id"),
        cur_ev.get::<String, _>("event_id")
    );
    assert!(cur_ev.get::<Option<String>, _>("quote_sample_id").is_none());
    assert!(
        cur_ev
            .get::<Option<i64>, _>("knowledge_ready_at_ms")
            .is_none()
    );
    assert!(
        cur_ev
            .get::<Option<String>, _>("evidence_version")
            .is_none()
    );

    let cur_win = sqlx::query(
        "SELECT window_id, run_id, route_hash, window_seq, start_block, end_block, status FROM opportunity_windows WHERE window_id = 'win-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(
        snap_win.get::<String, _>("window_id"),
        cur_win.get::<String, _>("window_id")
    );

    let cur_qs = sqlx::query(
        "SELECT sample_id, window_id, run_id, route_hash, block_number, input_amount_raw, output_amount_raw, anchor_id, anchor_hash, received_at_ms, knowledge_ready_at_ms, source_provenance, source_resolution, timing_uncertainty_ms, evidence_version FROM opportunity_quote_samples WHERE sample_id = 'qs-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(
        snap_qs.get::<String, _>("sample_id"),
        cur_qs.get::<String, _>("sample_id")
    );
    assert!(cur_qs.get::<Option<i64>, _>("received_at_ms").is_none());
    assert!(
        cur_qs
            .get::<Option<i64>, _>("knowledge_ready_at_ms")
            .is_none()
    );
    assert!(
        cur_qs
            .get::<Option<String>, _>("source_provenance")
            .is_none()
    );
    assert!(
        cur_qs
            .get::<Option<String>, _>("source_resolution")
            .is_none()
    );
    assert!(
        cur_qs
            .get::<Option<i64>, _>("timing_uncertainty_ms")
            .is_none()
    );
    assert!(
        cur_qs
            .get::<Option<String>, _>("evidence_version")
            .is_none()
    );

    let cur_cp = sqlx::query(
        "SELECT episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, target_time_ms, actual_state_time_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_resolution, received_at_ms, reconstructed_at_ms, timing_uncertainty_ms, boundary_block_number, boundary_block_hash, boundary_complete_prefix, boundary_covered_through_ms, boundary_source_agreement, evidence_version, gap_code, source_provenance FROM curve_points WHERE episode_id = 'ep-v5'",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(
        snap_cp.get::<String, _>("episode_id"),
        cur_cp.get::<String, _>("episode_id")
    );
    assert_eq!(
        snap_cp.get::<Option<String>, _>("profit_lower_raw"),
        cur_cp.get::<Option<String>, _>("profit_lower_raw")
    );
    // Verify newly added fields in v6 are NULL for existing v5 row
    assert!(cur_cp.get::<Option<i64>, _>("received_at_ms").is_none());
    assert!(
        cur_cp
            .get::<Option<i64>, _>("reconstructed_at_ms")
            .is_none()
    );
    assert!(
        cur_cp
            .get::<Option<i64>, _>("timing_uncertainty_ms")
            .is_none()
    );
    assert!(
        cur_cp
            .get::<Option<i64>, _>("boundary_block_number")
            .is_none()
    );
    assert!(
        cur_cp
            .get::<Option<String>, _>("boundary_block_hash")
            .is_none()
    );
    assert!(
        cur_cp
            .get::<Option<i64>, _>("boundary_complete_prefix")
            .is_none()
    );
    assert!(
        cur_cp
            .get::<Option<i64>, _>("boundary_covered_through_ms")
            .is_none()
    );
    assert!(
        cur_cp
            .get::<Option<String>, _>("boundary_source_agreement")
            .is_none()
    );
    assert!(
        cur_cp
            .get::<Option<String>, _>("evidence_version")
            .is_none()
    );
    assert!(cur_cp.get::<Option<String>, _>("gap_code").is_none());
    assert!(
        cur_cp
            .get::<Option<String>, _>("source_provenance")
            .is_none()
    );

    let cur_obs = sqlx::query(
        "SELECT run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest, anchor_id, block_hash, complete_prefix, source_provenance, evidence_version FROM opportunity_observation_ledger WHERE run_id = 'run-v5' AND block_number = 100",
    )
    .fetch_one(&pool)
    .await
    .unwrap();
    assert_eq!(
        snap_obs.get::<String, _>("run_id"),
        cur_obs.get::<String, _>("run_id")
    );
    assert_eq!(
        snap_obs.get::<String, _>("route_hash"),
        cur_obs.get::<String, _>("route_hash")
    );
    assert_eq!(
        snap_obs.get::<i64, _>("block_number"),
        cur_obs.get::<i64, _>("block_number")
    );
    assert_eq!(
        snap_obs.get::<i64, _>("observed_at_ms"),
        cur_obs.get::<i64, _>("observed_at_ms")
    );
    assert_eq!(
        snap_obs.get::<String, _>("classification"),
        cur_obs.get::<String, _>("classification")
    );
    assert_eq!(
        snap_obs.get::<String, _>("evidence_digest"),
        cur_obs.get::<String, _>("evidence_digest")
    );
    assert!(cur_obs.get::<Option<String>, _>("anchor_id").is_none());
    assert!(cur_obs.get::<Option<String>, _>("block_hash").is_none());
    assert!(cur_obs.get::<Option<i64>, _>("complete_prefix").is_none());
    assert!(
        cur_obs
            .get::<Option<String>, _>("source_provenance")
            .is_none()
    );
    assert!(
        cur_obs
            .get::<Option<String>, _>("evidence_version")
            .is_none()
    );

    // 6. Verify Store::get_curves marks old row explicitly as legacy/unverified and fails closed
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();
    let curves = store
        .get_curves("ep-v5", Some("R"), None, None)
        .await
        .unwrap();
    let r_pt = curves.iter().find(|p| p["horizon_ms"] == 0).unwrap();
    assert_eq!(r_pt["is_legacy_unverified"], true);
    assert_eq!(r_pt["status"], "UNKNOWN");
    assert_eq!(r_pt["reason"], "LEGACY_UNVERIFIED");
    assert!(r_pt["profit_lower_raw"].is_null());
    assert!(r_pt["profit_upper_raw"].is_null());
    assert_eq!(r_pt["stored_raw_status"], "OK");
    assert_eq!(r_pt["stored_raw_profit_lower"], "50000");

    // 7. Verify 0006 triggers fire on new inserts
    // R OK point without boundary proof rejected
    let r_no_proof = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, reconstructed_at_ms, selected_anchor_id, boot_id, source_provenance, source_resolution, evidence_version)
         VALUES ('ep-v5', 'R', 50, 'OK', NULL, '40000', '40000', 1050, 1000, 1000, 1200, 1200, 'anc-v5', 'boot-v5', 'DEMO', 'DEMO', 'v6')",
    )
    .execute(&pool)
    .await;
    assert!(r_no_proof.is_err());
    assert!(
        r_no_proof
            .unwrap_err()
            .to_string()
            .contains("BOUNDARY_UNPROVEN")
    );

    // C OK point with ready > target is rejected
    let c_bad = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, reconstructed_at_ms, selected_anchor_id, boot_id, source_provenance, source_resolution, evidence_version)
         VALUES ('ep-v5', 'C', 50, 'OK', NULL, '40000', '40000', 1050, 1000, 1000, 1200, 1200, 'anc-v5', 'boot-v5', 'DEMO', 'DEMO', 'v6')",
    )
    .execute(&pool)
    .await;
    assert!(c_bad.is_err());
    assert!(
        c_bad
            .unwrap_err()
            .to_string()
            .contains("FUTURE_KNOWLEDGE_OK_POINT")
    );

    // Capital event referencing unverified legacy v5 quote sample is rejected
    let ev_bad_quote = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, scenario_only, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-bad-q', 'run-v5', 'ep-v5', '1000000', 1000, 2000, 1, '0xbasev5', 'sc-v5', 'qs-v5', 1000, 'v6')",
    )
    .execute(&pool)
    .await;
    assert!(ev_bad_quote.is_err());
    assert!(
        ev_bad_quote
            .unwrap_err()
            .to_string()
            .contains("LEGACY_QUOTE_SAMPLE_REJECTED")
    );

    // Insert valid v6 quote sample
    sqlx::query(
        "INSERT INTO opportunity_quote_samples (sample_id, window_id, run_id, route_hash, block_number, input_amount_raw, output_amount_raw, anchor_id, anchor_hash, state_time_ms, evidence_status, created_at_ms, received_at_ms, knowledge_ready_at_ms, source_provenance, source_resolution, evidence_version)
         VALUES ('qs-v6-valid', 'win-v5', 'run-v5', '0xroutev5', 100, '1000000', '1050000', 'anc-v5', '0xhashv5', 1000, 'DEMO_SYNTHETIC', 1000, 1000, 1000, 'DEMO', 'DEMO', 'v6')",
    )
    .execute(&pool)
    .await
    .unwrap();

    // Capital event with selected_at < knowledge_ready is rejected
    let ev_bad_sel = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, scenario_only, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-bad-sel', 'run-v5', 'ep-v5', '1000000', 900, 2000, 1, '0xbasev5', 'sc-v5', 'qs-v6-valid', 1000, 'v6')",
    )
    .execute(&pool)
    .await;
    assert!(ev_bad_sel.is_err());
    assert!(
        ev_bad_sel
            .unwrap_err()
            .to_string()
            .contains("CAPITAL_SELECTED_BEFORE_KNOWLEDGE_READY")
    );

    // 8. PRAGMA integrity_check passes
    let check: String = sqlx::query_scalar("PRAGMA integrity_check")
        .fetch_one(&pool)
        .await
        .unwrap();
    assert_eq!(check, "ok");

    // 9. Empty/fresh full migration also passes
    let fresh_temp = tempdir().unwrap();
    let fresh_db = fresh_temp.path().join("fresh_full.sqlite");
    let fresh_store = Store::open(fresh_db.to_str().unwrap(), false)
        .await
        .unwrap();
    let fresh_check: String = sqlx::query_scalar("PRAGMA integrity_check")
        .fetch_one(fresh_store.pool())
        .await
        .unwrap();
    assert_eq!(fresh_check, "ok");
}

// =========================================================================
// COUNTEREXAMPLE 10:
// state=1000, target=2000, covered=1000 => R and C UNKNOWN; adequate coverage => eligible.
// =========================================================================
#[test]
fn test_counterexample_10_boundary_coverage_below_target_r_and_c_unknown() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };

    // covered_through_ms = 1000 < target_time_ms = 2000
    let proof_insufficient = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "DEMO".into(),
    };

    // BoundaryProof::validate returns BOUNDARY_COVERAGE_INSUFFICIENT
    let val_res = proof_insufficient.validate(&anchor, 2000, 1000);
    assert_eq!(val_res, Err("BOUNDARY_COVERAGE_INSUFFICIENT"));

    let obs_insufficient = HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1000,
        reconstructed_at_ms: Some(1000),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: Some(proof_insufficient),
        net_profit: Some(50_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    };

    let sel_insufficient = HorizonStateSelector::with_observations(vec![obs_insufficient]);

    // R selection at target 2000 with covered 1000 => UNKNOWN / BOUNDARY_COVERAGE_INSUFFICIENT
    let r_pt = sel_insufficient.select_for_horizon(
        SelectionStrategy::RetrospectiveFeedAligned,
        1000,
        2000,
        "b1",
    );
    assert_eq!(r_pt.status, "UNKNOWN");
    assert_eq!(
        r_pt.reason.as_deref(),
        Some("BOUNDARY_COVERAGE_INSUFFICIENT")
    );
    assert!(r_pt.profit.is_none());

    // C selection at target 2000 with covered 1000 => UNKNOWN / BOUNDARY_COVERAGE_INSUFFICIENT
    let c_pt = sel_insufficient.select_for_horizon(
        SelectionStrategy::CausalAvailableInformation,
        1000,
        2000,
        "b1",
    );
    assert_eq!(c_pt.status, "UNKNOWN");
    assert_eq!(
        c_pt.reason.as_deref(),
        Some("BOUNDARY_COVERAGE_INSUFFICIENT")
    );
    assert!(c_pt.profit.is_none());

    // Adequate coverage: covered_through_ms = 2000 >= target_time_ms = 2000
    let proof_adequate = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 2000,
        source_agreement: "DEMO".into(),
    };
    assert!(proof_adequate.validate(&anchor, 2000, 1000).is_ok());

    let obs_adequate = HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1000,
        reconstructed_at_ms: Some(1000),
        boot_id: "b1".into(),
        gap: false,
        boundary_proof: Some(proof_adequate),
        net_profit: Some(50_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    };

    let sel_adequate = HorizonStateSelector::with_observations(vec![obs_adequate]);
    let r_ok = sel_adequate.select_for_horizon(
        SelectionStrategy::RetrospectiveFeedAligned,
        1000,
        2000,
        "b1",
    );
    assert_eq!(r_ok.status, "OK");
    assert_eq!(r_ok.profit, Some(50_000));

    let c_ok = sel_adequate.select_for_horizon(
        SelectionStrategy::CausalAvailableInformation,
        1000,
        2000,
        "b1",
    );
    assert_eq!(c_ok.status, "OK");
    assert_eq!(c_ok.profit, Some(50_000));
}

// =========================================================================
// COUNTEREXAMPLE 11:
// Direct SQL and Store bypass tests for R without proof, C bad clock order,
// incomplete prefix, source mismatch, proof coverage below target, and API null uncertainty.
// =========================================================================
#[tokio::test]
async fn test_counterexample_11_direct_sql_and_store_bypass_rejections() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("bypass_tests.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO", 1000, 1000)
        .await
        .unwrap();

    // Save incomplete anchor directly to SQL to bypass store validation
    sqlx::query(
        "INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms)
         VALUES ('anc-incomplete', 4663, 101, ?, 'DEMO', 0, 1000, 1000)",
    )
    .bind(h(101))
    .execute(store.pool())
    .await
    .unwrap();

    store
        .record_run("run-bypass", "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();
    store
        .save_episode(
            "ep-bypass",
            "run-bypass",
            "0xroute",
            "0xbase",
            "1000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    // 1. R without proof rejected in Store and direct SQL
    let r_store_no_proof = store
        .save_curve_point_v6(
            "ep-bypass",
            "R",
            0,
            "OK",
            None,
            None,
            "DEMO",
            Some("100"),
            Some("100"),
            Some(&anchor.anchor_id()),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            None,
            Some("DEMO"),
            Some("b1"),
            None,
        )
        .await;
    assert!(r_store_no_proof.is_err());
    assert!(
        r_store_no_proof
            .unwrap_err()
            .to_string()
            .contains("BOUNDARY_UNPROVEN")
    );

    let r_sql_no_proof = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_provenance, source_resolution, profit_lower_raw, profit_upper_raw, evidence_version)
         VALUES ('ep-bypass', 'R', 0, 'OK', 1000, 1000, 1000, 1000, ?, 'b1', 'DEMO', 'DEMO', '100', '100', 'v6')",
    )
    .bind(anchor.anchor_id())
    .execute(store.pool())
    .await;
    assert!(r_sql_no_proof.is_err());
    assert!(
        r_sql_no_proof
            .unwrap_err()
            .to_string()
            .contains("BOUNDARY_UNPROVEN")
    );

    // 2. C bad clock order: actual > received rejected in Store and direct SQL
    let c_bad_clock_store = store
        .save_curve_point_v6(
            "ep-bypass",
            "C",
            0,
            "OK",
            None,
            None,
            "DEMO",
            Some("100"),
            Some("100"),
            Some(&anchor.anchor_id()),
            Some(2000),
            Some(1200),
            Some(1000),
            Some(1500),
            Some(1500),
            None,
            Some("DEMO"),
            Some("b1"),
            None,
        )
        .await;
    assert!(c_bad_clock_store.is_err());
    assert!(
        c_bad_clock_store
            .unwrap_err()
            .to_string()
            .contains("CLOCK_COHERENCE_MISMATCH")
    );

    let c_bad_clock_sql = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_provenance, source_resolution, profit_lower_raw, profit_upper_raw, evidence_version)
         VALUES ('ep-bypass', 'C', 0, 'OK', 2000, 1200, 1000, 1500, ?, 'b1', 'DEMO', 'DEMO', '100', '100', 'v6')",
    )
    .bind(anchor.anchor_id())
    .execute(store.pool())
    .await;
    assert!(c_bad_clock_sql.is_err());
    assert!(
        c_bad_clock_sql
            .unwrap_err()
            .to_string()
            .contains("CLOCK_COHERENCE_MISMATCH")
    );

    // 3. Incomplete-prefix quote sample and curve point rejected
    let qs_sql_incomplete = sqlx::query(
        "INSERT INTO opportunity_quote_samples (sample_id, run_id, route_hash, block_number, input_amount_raw, output_amount_raw, anchor_id, anchor_hash, state_time_ms, evidence_status, created_at_ms, received_at_ms, knowledge_ready_at_ms, source_provenance, source_resolution, evidence_version)
         VALUES ('qs-bad-anc', 'run-bypass', '0xroute', 101, '1000000', '1050000', 'anc-incomplete', ?, 1000, 'DEMO_SYNTHETIC', 1000, 1000, 1000, 'DEMO', 'DEMO', 'v6')",
    )
    .bind(h(101))
    .execute(store.pool())
    .await;
    assert!(qs_sql_incomplete.is_err());
    assert!(
        qs_sql_incomplete
            .unwrap_err()
            .to_string()
            .contains("UNVERIFIED_STATE_ANCHOR")
    );

    let cp_sql_incomplete_anc = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_provenance, source_resolution, profit_lower_raw, profit_upper_raw, evidence_version)
         VALUES ('ep-bypass', 'R', 0, 'OK', 1000, 1000, 1000, 1000, 'anc-incomplete', 'b1', 'DEMO', 'DEMO', '100', '100', 'v6')",
    )
    .execute(store.pool())
    .await;
    assert!(cp_sql_incomplete_anc.is_err());
    assert!(
        cp_sql_incomplete_anc
            .unwrap_err()
            .to_string()
            .contains("UNVERIFIED_STATE_ANCHOR")
    );

    // 4. Source mismatch between proof and anchor rejected
    let proof_src_mismatch = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "FAKE_RPC".into(),
    };
    let src_mismatch_store = store
        .save_curve_point_v6(
            "ep-bypass",
            "R",
            0,
            "OK",
            None,
            None,
            "DEMO",
            Some("100"),
            Some("100"),
            Some(&anchor.anchor_id()),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            None,
            Some("DEMO"),
            Some("b1"),
            Some(&proof_src_mismatch),
        )
        .await;
    assert!(src_mismatch_store.is_err());
    assert!(
        src_mismatch_store
            .unwrap_err()
            .to_string()
            .contains("SOURCE_AGREEMENT_MISMATCH")
    );

    let src_mismatch_sql = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_provenance, source_resolution, profit_lower_raw, profit_upper_raw, boundary_block_number, boundary_block_hash, boundary_complete_prefix, boundary_covered_through_ms, boundary_source_agreement, evidence_version)
         VALUES ('ep-bypass', 'R', 0, 'OK', 1000, 1000, 1000, 1000, ?, 'b1', 'DEMO', 'DEMO', '100', '100', 100, ?, 1, 1000, 'FAKE_RPC', 'v6')",
    )
    .bind(anchor.anchor_id())
    .bind(h(100))
    .execute(store.pool())
    .await;
    assert!(src_mismatch_sql.is_err());
    assert!(
        src_mismatch_sql
            .unwrap_err()
            .to_string()
            .contains("SOURCE_AGREEMENT_MISMATCH")
    );

    // 5. Proof coverage below target rejected in Store and direct SQL
    let proof_low_cov = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "DEMO".into(),
    };
    let cov_below_store = store
        .save_curve_point_v6(
            "ep-bypass",
            "R",
            500,
            "OK",
            None,
            None,
            "DEMO",
            Some("100"),
            Some("100"),
            Some(&anchor.anchor_id()),
            Some(1500),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            None,
            Some("DEMO"),
            Some("b1"),
            Some(&proof_low_cov),
        )
        .await;
    assert!(cov_below_store.is_err());
    assert!(
        cov_below_store
            .unwrap_err()
            .to_string()
            .contains("BOUNDARY_COVERAGE_INSUFFICIENT")
    );

    let cov_below_sql = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_provenance, source_resolution, profit_lower_raw, profit_upper_raw, boundary_block_number, boundary_block_hash, boundary_complete_prefix, boundary_covered_through_ms, boundary_source_agreement, evidence_version)
         VALUES ('ep-bypass', 'R', 500, 'OK', 1500, 1000, 1000, 1000, ?, 'b1', 'DEMO', 'DEMO', '100', '100', 100, ?, 1, 1000, 'DEMO', 'v6')",
    )
    .bind(anchor.anchor_id())
    .bind(h(100))
    .execute(store.pool())
    .await;
    assert!(cov_below_sql.is_err());
    assert!(
        cov_below_sql
            .unwrap_err()
            .to_string()
            .contains("BOUNDARY_COVERAGE_INSUFFICIENT")
    );

    // 6. API null uncertainty: timing_uncertainty_ms NULL returns JSON null
    let proof_valid = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "DEMO".into(),
    };
    store
        .save_curve_point_v6(
            "ep-bypass",
            "R",
            0,
            "OK",
            None,
            None,
            "DEMO",
            Some("100"),
            Some("100"),
            Some(&anchor.anchor_id()),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            None,
            Some("DEMO"),
            Some("b1"),
            Some(&proof_valid),
        )
        .await
        .unwrap();

    let curves = store
        .get_curves("ep-bypass", Some("R"), None, None)
        .await
        .unwrap();
    let pt = curves.iter().find(|p| p["horizon_ms"] == 0).unwrap();
    assert!(pt["timing_uncertainty_ms"].is_null());
    let serialized = serde_json::to_string(&pt).unwrap();
    assert!(serialized.contains("\"timing_uncertainty_ms\":null"));
}

// =========================================================================
// COUNTEREXAMPLE 12:
// Honest UNKNOWN with no anchor/times but structured gap/source persists.
// =========================================================================
#[tokio::test]
async fn test_counterexample_12_honest_unknown_with_no_anchor_times_persists() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("honest_unknown.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    store
        .record_run("run-unk", "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();
    store
        .save_episode(
            "ep-unk", "run-unk", "0xroute", "0xbase", "1000000", "A", None, None,
        )
        .await
        .unwrap();

    // Save UNKNOWN via Store: no anchor, no state time, no ready time, but structured gap reason & source
    store
        .save_curve_point_v6(
            "ep-unk",
            "R",
            0,
            "UNKNOWN",
            Some("SOURCE_UNAVAILABLE"),
            Some("SOURCE_UNAVAILABLE"),
            "DEMO_SYNTHETIC_REPLAY",
            None,
            None,
            None,
            Some(1000),
            None,
            None,
            None,
            None,
            None,
            Some("DEMO_SYNTHETIC_REPLAY"),
            None,
            None,
        )
        .await
        .unwrap();

    // Also verify via direct SQL insert:
    sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, gap_code, source_provenance, target_time_ms, source_resolution, evidence_version)
         VALUES ('ep-unk', 'C', 0, 'UNKNOWN', 'SOURCE_UNAVAILABLE', 'SOURCE_UNAVAILABLE', 'DEMO_SYNTHETIC_REPLAY', 1000, 'DEMO_SYNTHETIC_REPLAY', 'v6')",
    )
    .execute(store.pool())
    .await
    .unwrap();

    // Query back via Store::get_curves: verify all fields honest
    let curves_r = store
        .get_curves("ep-unk", Some("R"), None, None)
        .await
        .unwrap();
    let r_pt = curves_r.iter().find(|p| p["horizon_ms"] == 0).unwrap();
    assert_eq!(r_pt["status"], "UNKNOWN");
    assert_eq!(r_pt["reason"], "SOURCE_UNAVAILABLE");
    assert!(r_pt["profit_lower_raw"].is_null());
    assert!(r_pt["selected_anchor_id"].is_null());
    assert!(r_pt["actual_state_time_ms"].is_null());
    assert!(r_pt["knowledge_ready_ms"].is_null());
    assert_eq!(r_pt["source_resolution"], "DEMO_SYNTHETIC_REPLAY");
    assert_eq!(r_pt["is_legacy_unverified"], false);

    let curves_c = store
        .get_curves("ep-unk", Some("C"), None, None)
        .await
        .unwrap();
    let c_pt = curves_c.iter().find(|p| p["horizon_ms"] == 0).unwrap();
    assert_eq!(c_pt["status"], "UNKNOWN");
    assert_eq!(c_pt["reason"], "SOURCE_UNAVAILABLE");
    assert!(c_pt["profit_lower_raw"].is_null());
    assert!(c_pt["selected_anchor_id"].is_null());
    assert_eq!(c_pt["source_resolution"], "DEMO_SYNTHETIC_REPLAY");
}

// =========================================================================
// COUNTEREXAMPLE 13:
// Late reconstruction R OK/C UNKNOWN and R stores true ready/reconstructed.
// =========================================================================
#[tokio::test]
async fn test_counterexample_13_late_reconstruction_r_ok_c_unknown_true_ready_reconstructed() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("late_recon.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO", 1000, 1000)
        .await
        .unwrap();
    store
        .record_run("run-recon", "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();
    store
        .save_episode(
            "ep-recon",
            "run-recon",
            "0xroute",
            "0xbase",
            "1000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    let proof = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 5000,
        source_agreement: "DEMO".into(),
    };

    // Late reconstruction: state_time = 1000, target = 1000, ready = 5000, reconstructed = 5000
    // Under R: Allowed with complete proof covering target -> OK
    store
        .save_curve_point_v6(
            "ep-recon",
            "R",
            0,
            "OK",
            None,
            None,
            "DEMO",
            Some("88000"),
            Some("88000"),
            Some(&anchor.anchor_id()),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(5000),
            Some(5000),
            None,
            Some("DEMO"),
            Some("b1"),
            Some(&proof),
        )
        .await
        .unwrap();

    // Verify R stored true ready and true reconstructed in DB (never clamped to target 1000)
    let curves = store
        .get_curves("ep-recon", Some("R"), None, None)
        .await
        .unwrap();
    let r_pt = curves.iter().find(|p| p["horizon_ms"] == 0).unwrap();
    assert_eq!(r_pt["status"], "OK");
    assert_eq!(r_pt["profit_lower_raw"], "88000");
    assert_eq!(r_pt["actual_state_time_ms"], 1000);
    assert_eq!(r_pt["knowledge_ready_ms"], 5000);
    assert_eq!(r_pt["reconstructed_at_ms"], 5000);

    // Under C: ready (5000) > target (1000) -> Rejected as OK, saved as UNKNOWN
    let c_bad_ok = store
        .save_curve_point_v6(
            "ep-recon",
            "C",
            0,
            "OK",
            None,
            None,
            "DEMO",
            Some("88000"),
            Some("88000"),
            Some(&anchor.anchor_id()),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(5000),
            Some(5000),
            None,
            Some("DEMO"),
            Some("b1"),
            Some(&proof),
        )
        .await;
    assert!(c_bad_ok.is_err());
    assert!(
        c_bad_ok
            .unwrap_err()
            .to_string()
            .contains("FUTURE_KNOWLEDGE_OK_POINT")
    );

    store
        .save_curve_point_v6(
            "ep-recon",
            "C",
            0,
            "UNKNOWN",
            Some("FUTURE_KNOWLEDGE"),
            Some("FUTURE_KNOWLEDGE"),
            "DEMO",
            None,
            None,
            Some(&anchor.anchor_id()),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(5000),
            Some(5000),
            None,
            Some("DEMO"),
            Some("b1"),
            Some(&proof),
        )
        .await
        .unwrap();

    let curves2 = store
        .get_curves("ep-recon", Some("C"), None, None)
        .await
        .unwrap();
    let c_pt = curves2.iter().find(|p| p["horizon_ms"] == 0).unwrap();
    assert_eq!(c_pt["status"], "UNKNOWN");
    assert_eq!(c_pt["reason"], "FUTURE_KNOWLEDGE");
    assert!(c_pt["profit_lower_raw"].is_null());
}

// =========================================================================
// LUNA / XHIGH ROUND 3 DIRECT BYPASS PROBES:
// Tests every executable bypass rejected in direct SQL and Store layers.
// =========================================================================
#[tokio::test]
async fn test_luna_round3_semantic_bypasses_rejected_direct_sql_and_store() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("luna_round3.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1000, 1000)
        .await
        .unwrap();
    store
        .record_run("run-luna3", "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();
    store
        .save_episode(
            "ep-luna3",
            "run-luna3",
            "0xroute",
            "0xbase",
            "1000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    // ---------------------------------------------------------------------
    // 1. New curve_points INSERT without evidence_version='v6' rejected
    // ---------------------------------------------------------------------
    let cp_null_ver = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, gap_code, source_provenance, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_resolution, profit_lower_raw, profit_upper_raw, evidence_version)
         VALUES ('ep-luna3', 'R', 0, 'UNKNOWN', 'SOURCE_UNAVAILABLE', 'SOURCE_UNAVAILABLE', 'DEMO_SYNTHETIC_REPLAY', 1000, NULL, NULL, NULL, NULL, NULL, 'DEMO_SYNTHETIC_REPLAY', NULL, NULL, NULL)",
    )
    .execute(store.pool())
    .await;
    assert!(cp_null_ver.is_err(), "NULL evidence_version must reject");
    assert!(
        cp_null_ver
            .unwrap_err()
            .to_string()
            .contains("INVALID_EVIDENCE_VERSION")
    );

    let cp_bad_ver = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, gap_code, source_provenance, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_resolution, profit_lower_raw, profit_upper_raw, evidence_version)
         VALUES ('ep-luna3', 'R', 0, 'UNKNOWN', 'SOURCE_UNAVAILABLE', 'SOURCE_UNAVAILABLE', 'DEMO_SYNTHETIC_REPLAY', 1000, NULL, NULL, NULL, NULL, NULL, 'DEMO_SYNTHETIC_REPLAY', NULL, NULL, 'v5')",
    )
    .execute(store.pool())
    .await;
    assert!(cp_bad_ver.is_err(), "Non-v6 evidence_version must reject");
    assert!(
        cp_bad_ver
            .unwrap_err()
            .to_string()
            .contains("INVALID_EVIDENCE_VERSION")
    );

    // ---------------------------------------------------------------------
    // 2. v6 OK with NULL received_at_ms rejected in SQL and Store
    // ---------------------------------------------------------------------
    let cp_ok_null_received_sql = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_provenance, source_resolution, profit_lower_raw, profit_upper_raw, boundary_block_number, boundary_block_hash, boundary_complete_prefix, boundary_covered_through_ms, boundary_source_agreement, evidence_version)
         VALUES ('ep-luna3', 'R', 0, 'OK', 1000, 1000, NULL, 1000, ?, 'b1', 'DEMO_SYNTHETIC_REPLAY', 'DEMO_SYNTHETIC_REPLAY', '100', '100', 100, ?, 1, 1000, 'DEMO_SYNTHETIC_REPLAY', 'v6')",
    )
    .bind(anchor.anchor_id())
    .bind(h(100))
    .execute(store.pool())
    .await;
    assert!(
        cp_ok_null_received_sql.is_err(),
        "OK with NULL received_at_ms must reject in SQL"
    );
    assert!(
        cp_ok_null_received_sql
            .unwrap_err()
            .to_string()
            .contains("MISSING_MANDATORY_POINT_TIMING_AND_EVIDENCE")
    );

    let proof_valid = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: h(100),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "DEMO_SYNTHETIC_REPLAY".into(),
    };
    let cp_ok_null_received_store = store
        .save_curve_point_v6(
            "ep-luna3",
            "R",
            0,
            "OK",
            None,
            None,
            "DEMO_SYNTHETIC_REPLAY",
            Some("100"),
            Some("100"),
            Some(&anchor.anchor_id()),
            Some(1000),
            Some(1000),
            None, // NULL received_at_ms!
            Some(1000),
            Some(1000),
            None,
            Some("DEMO_SYNTHETIC_REPLAY"),
            Some("b1"),
            Some(&proof_valid),
        )
        .await;
    assert!(
        cp_ok_null_received_store.is_err(),
        "OK with NULL received_at_ms must reject in Store"
    );
    assert!(
        cp_ok_null_received_store
            .unwrap_err()
            .to_string()
            .contains("MISSING_MANDATORY_POINT_TIMING_AND_EVIDENCE")
    );

    // ---------------------------------------------------------------------
    // 3. UNKNOWN with arbitrary gap_code (e.g. 'foo') rejected in SQL & Store
    // ---------------------------------------------------------------------
    let cp_unk_bad_gap_sql = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, gap_code, source_provenance, target_time_ms, evidence_version)
         VALUES ('ep-luna3', 'R', 0, 'UNKNOWN', 'arbitrary reason', 'foo', 'DEMO_SYNTHETIC_REPLAY', 1000, 'v6')",
    )
    .execute(store.pool())
    .await;
    assert!(
        cp_unk_bad_gap_sql.is_err(),
        "UNKNOWN with arbitrary gap_code must reject in SQL"
    );
    assert!(
        cp_unk_bad_gap_sql
            .unwrap_err()
            .to_string()
            .contains("INVALID_UNKNOWN_GAP_CODE")
    );

    let cp_unk_bad_gap_store = store
        .save_curve_point_v6(
            "ep-luna3",
            "R",
            0,
            "UNKNOWN",
            Some("arbitrary reason"),
            Some("foo"), // Invalid gap_code!
            "DEMO_SYNTHETIC_REPLAY",
            None,
            None,
            None,
            Some(1000),
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
        )
        .await;
    assert!(
        cp_unk_bad_gap_store.is_err(),
        "UNKNOWN with arbitrary gap_code must reject in Store"
    );
    assert!(
        cp_unk_bad_gap_store
            .unwrap_err()
            .to_string()
            .contains("INVALID_UNKNOWN_GAP_CODE")
    );

    // ---------------------------------------------------------------------
    // 4. UNKNOWN with empty/missing source_provenance rejected in SQL & Store
    // ---------------------------------------------------------------------
    let cp_unk_no_prov_sql = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, gap_code, source_provenance, target_time_ms, evidence_version)
         VALUES ('ep-luna3', 'R', 0, 'UNKNOWN', 'SOURCE_UNAVAILABLE', 'SOURCE_UNAVAILABLE', '', 1000, 'v6')",
    )
    .execute(store.pool())
    .await;
    assert!(
        cp_unk_no_prov_sql.is_err(),
        "UNKNOWN with empty source_provenance must reject in SQL"
    );
    assert!(
        cp_unk_no_prov_sql
            .unwrap_err()
            .to_string()
            .contains("INVALID_UNKNOWN_CURVE_POINT_EVIDENCE")
    );

    let cp_unk_no_prov_store = store
        .save_curve_point_v6(
            "ep-luna3",
            "R",
            0,
            "UNKNOWN",
            Some("SOURCE_UNAVAILABLE"),
            Some("SOURCE_UNAVAILABLE"),
            "", // Empty provenance!
            None,
            None,
            None,
            Some(1000),
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
        )
        .await;
    assert!(
        cp_unk_no_prov_store.is_err(),
        "UNKNOWN with empty provenance must reject in Store"
    );
    assert!(
        cp_unk_no_prov_store
            .unwrap_err()
            .to_string()
            .contains("INVALID_UNKNOWN_CURVE_POINT_EVIDENCE")
    );

    // ---------------------------------------------------------------------
    // 5. Valid quote sample insertion & quote invariants
    // ---------------------------------------------------------------------
    // Incomplete prefix quote sample rejected
    sqlx::query(
        "INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms)
         VALUES ('anc-inc', 4663, 101, ?, 'DEMO_SYNTHETIC_REPLAY', 0, 1000, 1000)",
    )
    .bind(h(101))
    .execute(store.pool())
    .await
    .unwrap();

    let qs_inc_prefix = store
        .save_quote_sample(
            "qs-inc",
            None,
            "run-luna3",
            "0xroute",
            101,
            "1000000",
            "1050000",
            Some(0),
            Some("50000"),
            Some("anc-inc"),
            Some(&h(101)),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC_REPLAY",
            "DEMO_SYNTHETIC_REPLAY",
            None,
        )
        .await;
    assert!(
        qs_inc_prefix.is_err(),
        "Incomplete prefix quote must reject in Store"
    );
    assert!(
        qs_inc_prefix
            .unwrap_err()
            .to_string()
            .contains("UNVERIFIED_STATE_ANCHOR")
    );

    // Cross-block carry quote sample rejected (anchor block 100, quote block 999)
    let qs_cross_block = store
        .save_quote_sample(
            "qs-cross",
            None,
            "run-luna3",
            "0xroute",
            999, // Mismatched block!
            "1000000",
            "1050000",
            Some(0),
            Some("50000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC_REPLAY",
            "DEMO_SYNTHETIC_REPLAY",
            None,
        )
        .await;
    assert!(
        qs_cross_block.is_err(),
        "Cross-block quote must reject in Store"
    );
    assert!(
        qs_cross_block
            .unwrap_err()
            .to_string()
            .contains("CROSS_BLOCK_ANCHOR")
    );

    // Valid quote sample succeeds
    store
        .save_quote_sample(
            "qs-valid",
            None,
            "run-luna3",
            "0xroute",
            100,
            "1000000",
            "1050000",
            Some(0),
            Some("50000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1200, // ready at 1200
            "DEMO_SYNTHETIC_REPLAY",
            "DEMO_SYNTHETIC_REPLAY",
            None,
        )
        .await
        .unwrap();

    // Setup scenario for capital events
    sqlx::query(
        "INSERT INTO capital_scenarios (scenario_id, run_id, base_token_address, initial_capital_raw, lock_model, observed_ms, status)
         VALUES ('sc-luna3', 'run-luna3', '0xbase', '1000000', 'FIXED_MS', 1000, 'VALID')",
    )
    .execute(store.pool())
    .await
    .unwrap();

    // ---------------------------------------------------------------------
    // 6. Capital event binding invariants
    // ---------------------------------------------------------------------
    // NULL evidence_version rejected
    let ev_null_ver = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-null-ver', 'run-luna3', 'ep-luna3', '1000000', 1200, 2000, '0xbase', 'sc-luna3', 'qs-valid', 1200, NULL)",
    )
    .execute(store.pool())
    .await;
    assert!(
        ev_null_ver.is_err(),
        "NULL version capital event must reject"
    );
    assert!(
        ev_null_ver
            .unwrap_err()
            .to_string()
            .contains("INVALID_EVIDENCE_VERSION")
    );

    // NULL quote_sample_id rejected
    let ev_null_qs = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-null-qs', 'run-luna3', 'ep-luna3', '1000000', 1200, 2000, '0xbase', 'sc-luna3', NULL, 1200, 'v6')",
    )
    .execute(store.pool())
    .await;
    assert!(ev_null_qs.is_err(), "NULL quote_sample_id must reject");
    assert!(
        ev_null_qs
            .unwrap_err()
            .to_string()
            .contains("CAPITAL_EVENT_QUOTE_REQUIRED")
    );

    // Fake caller ready=0 (mismatched from quote ready=1200) rejected
    let ev_fake_ready = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-fake-ready', 'run-luna3', 'ep-luna3', '1000000', 1200, 2000, '0xbase', 'sc-luna3', 'qs-valid', 0, 'v6')",
    )
    .execute(store.pool())
    .await;
    assert!(
        ev_fake_ready.is_err(),
        "Fake ready=0 must reject against quote ready=1200"
    );
    assert!(
        ev_fake_ready
            .unwrap_err()
            .to_string()
            .contains("CAPITAL_EVENT_READY_MISMATCH")
    );

    // Mismatched run rejected
    let ev_bad_run = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-bad-run', 'different-run', 'ep-luna3', '1000000', 1200, 2000, '0xbase', 'sc-luna3', 'qs-valid', 1200, 'v6')",
    )
    .execute(store.pool())
    .await;
    assert!(ev_bad_run.is_err(), "Mismatched run_id must reject");
    assert!(
        ev_bad_run
            .unwrap_err()
            .to_string()
            .contains("CAPITAL_EVENT_RUN_MISMATCH")
    );

    // Mismatched amount rejected
    let ev_bad_amt = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-bad-amt', 'run-luna3', 'ep-luna3', '999999', 1200, 2000, '0xbase', 'sc-luna3', 'qs-valid', 1200, 'v6')",
    )
    .execute(store.pool())
    .await;
    assert!(ev_bad_amt.is_err(), "Mismatched amount must reject");
    assert!(
        ev_bad_amt
            .unwrap_err()
            .to_string()
            .contains("CAPITAL_EVENT_AMOUNT_MISMATCH")
    );

    // selected_at < ready rejected
    let ev_early_selected = store
        .save_capital_event_v6(
            "ev-early",
            "run-luna3",
            "ep-luna3",
            "1000000",
            1100, // < 1200 ready!
            2000,
            "0xbase",
            "sc-luna3",
            "qs-valid",
            None,
        )
        .await;
    assert!(
        ev_early_selected.is_err(),
        "selected_at < ready must reject"
    );
    assert!(
        ev_early_selected
            .unwrap_err()
            .to_string()
            .contains("CAPITAL_SELECTED_BEFORE_KNOWLEDGE_READY")
    );

    // selected_at == ready succeeds
    store
        .save_capital_event_v6(
            "ev-valid",
            "run-luna3",
            "ep-luna3",
            "1000000",
            1200, // exactly equals ready
            2000,
            "0xbase",
            "sc-luna3",
            "qs-valid",
            None, // auto-derives 1200
        )
        .await
        .unwrap();

    // ---------------------------------------------------------------------
    // 7. Opportunity observation ledger & window boundary enforcement
    // ---------------------------------------------------------------------
    let aid = anchor.anchor_id();
    let obs_cross = OpportunityObservationEvidence::with_provenance(
        Some("50000"),
        true,
        true,
        Some(&aid),
        Some(&anchor.block_hash),
        Some(100),
        Some(true),
        Some("DEMO_SYNTHETIC_REPLAY"),
    );
    let cross_res = store
        .process_opportunity_observation("run-luna3", "0xroute", 999, 1000, &[obs_cross])
        .await;
    assert!(cross_res.is_err(), "Cross-block anchor must reject");
    assert!(
        cross_res
            .unwrap_err()
            .to_string()
            .contains("CROSS_BLOCK_ANCHOR")
    );

    let h101 = h(101);
    let obs_inc = OpportunityObservationEvidence::with_provenance(
        Some("50000"),
        true,
        true,
        Some("anc-inc"),
        Some(&h101),
        Some(101),
        Some(false),
        Some("DEMO_SYNTHETIC_REPLAY"),
    );
    let inc_res = store
        .process_opportunity_observation("run-luna3", "0xroute", 101, 1000, &[obs_inc])
        .await;
    assert!(inc_res.is_err(), "Incomplete prefix anchor must reject");
    assert!(
        inc_res
            .unwrap_err()
            .to_string()
            .contains("INCOMPLETE_PREFIX")
    );

    // Incomplete data evidence does not open a window
    let obs_incomplete_data = OpportunityObservationEvidence::new(
        Some("50000"),
        true,
        false, // state_complete = false
        Some(&aid),
        Some(&anchor.block_hash),
    );
    let incomp_win = store
        .process_opportunity_observation("run-luna3", "0xroute", 100, 1000, &[obs_incomplete_data])
        .await
        .unwrap();
    assert!(
        incomp_win.is_none(),
        "Incomplete evidence must never open a window"
    );

    // Conflicting evidence on same block rejects with EVIDENCE_CONFLICT
    let obs_conflict = OpportunityObservationEvidence::with_provenance(
        Some("50000"),
        true,
        true,
        Some(&aid),
        Some(&anchor.block_hash),
        Some(100),
        Some(true),
        Some("DEMO_SYNTHETIC_REPLAY"),
    );
    let conflict_res = store
        .process_opportunity_observation("run-luna3", "0xroute", 100, 1000, &[obs_conflict])
        .await;
    assert!(
        conflict_res.is_err(),
        "Conflicting evidence on same block must reject"
    );
    assert!(
        conflict_res
            .unwrap_err()
            .to_string()
            .contains("EVIDENCE_CONFLICT")
    );

    // Verified positive evidence opens a window on new block
    let anchor102 = Anchor {
        chain_id: 4663,
        block_number: 102,
        block_hash: h(102),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor102, "DEMO_SYNTHETIC_REPLAY", 1000, 1000)
        .await
        .unwrap();
    let aid102 = anchor102.anchor_id();
    let obs_pos = OpportunityObservationEvidence::with_provenance(
        Some("50000"),
        true,
        true,
        Some(&aid102),
        Some(&anchor102.block_hash),
        Some(102),
        Some(true),
        Some("DEMO_SYNTHETIC_REPLAY"),
    );
    let pos_win = store
        .process_opportunity_observation("run-luna3", "0xroute", 102, 1000, &[obs_pos])
        .await
        .unwrap();
    assert!(
        pos_win.is_some(),
        "Verified positive evidence must open a window"
    );
}

// =========================================================================
// PROBE C1:
// Full 7-size grid: 5 blocks * 7 sizes = 35 quote samples, 140 decisions
// =========================================================================
#[tokio::test]
async fn probe_c1_full_7_size_grid_and_decision_ledger() {
    let dir = tempdir().unwrap();
    let db_path = dir.path().join("c1.db");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-c1";
    store
        .record_run(run_id, "OBSERVATION", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let capitals = [
        ("sc-100", 100u64),
        ("sc-300", 300u64),
        ("sc-500", 500u64),
        ("sc-1000", 1000u64),
    ];
    let mut schedulers: Vec<(u64, String, rh_ats::scheduler::CapitalScheduler)> = capitals
        .iter()
        .map(|(sc_id, cap)| {
            (
                *cap,
                sc_id.to_string(),
                rh_ats::scheduler::CapitalScheduler::with_scenario(
                    Amount::from_u64(cap * 1_000_000),
                    "USDC",
                    Some(sc_id.to_string()),
                ),
            )
        })
        .collect();

    let sizes = [25u64, 50, 100, 200, 300, 500, 1000];
    for b in 1..=5 {
        let block_num = 200 + b;
        let anchor = Anchor {
            chain_id: 4663,
            block_number: block_num,
            block_hash: h(block_num),
            complete_prefix: true,
        };
        store
            .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1000 * b, 1000 * b + 10)
            .await
            .unwrap();
        let ready_ms = 1000 * b + 10;
        let ep_id = format!("ep-c1-{}", block_num);
        store
            .save_episode(
                &ep_id,
                run_id,
                "0xroute",
                "USDC",
                "100000000",
                "UNSUPPORTED",
                None,
                None,
            )
            .await
            .unwrap();

        for &sz in &sizes {
            let sample_id = format!("{}:0xroute:{}:{}", run_id, block_num, sz);
            let amt_raw = (sz * 1_000_000).to_string();
            let net_profit = if b % 2 == 1 { (sz as i128) * 100 } else { -500 };
            let net_profit_raw = net_profit.to_string();

            store
                .save_quote_sample(
                    &sample_id,
                    None,
                    run_id,
                    "0xroute",
                    block_num,
                    &amt_raw,
                    &((sz * 1_000_000 + 1000).to_string()),
                    Some(50_000),
                    Some(&net_profit_raw),
                    Some(&anchor.anchor_id()),
                    Some(&anchor.block_hash),
                    Some(1000 * b),
                    "DEMO_SYNTHETIC",
                    1000 * b,
                    1000 * b,
                    ready_ms,
                    "DEMO_SYNTHETIC_REPLAY",
                    "12ms_BLOCK_TICK",
                    Some(0),
                )
                .await
                .unwrap();

            for (_cap, _sc_id, sched) in &mut schedulers {
                let _dec = sched.evaluate_candidate(
                    run_id,
                    &sample_id,
                    &ep_id,
                    block_num,
                    &Amount::parse(&amt_raw).unwrap(),
                    true,
                    Some(net_profit),
                    ready_ms,
                    ready_ms,
                    1000,
                    &["0xpool1".into()],
                );
            }
        }
    }

    for (_cap, scenario_id, sched) in &schedulers {
        let scenario_record =
            sched.compute_scenario_metrics(scenario_id, run_id, 1000, 6000, "FIXED_1000MS");
        store.save_capital_scenario(&scenario_record).await.unwrap();
        for evt in sched.events() {
            let quote_id = evt.quote_sample_id.as_deref().unwrap_or("");
            store
                .save_capital_event_v6(
                    &evt.event_id,
                    run_id,
                    &evt.episode_id,
                    &evt.amount_in.0.to_string(),
                    evt.selected_at_ms,
                    evt.release_at_ms,
                    "USDC",
                    scenario_id,
                    quote_id,
                    evt.knowledge_ready_at_ms,
                )
                .await
                .unwrap();
        }
        for dec in sched.decisions() {
            store.save_capital_decision(dec).await.unwrap();
        }
    }

    let quotes_count = sqlx::query_scalar::<_, i64>(
        "SELECT COUNT(*) FROM opportunity_quote_samples WHERE run_id = ?",
    )
    .bind(run_id)
    .fetch_one(store.pool())
    .await
    .unwrap();
    assert_eq!(quotes_count, 35, "5 blocks * 7 sizes = 35 quote samples");

    let decisions_count = store
        .count_capital_decisions(Some(run_id), None)
        .await
        .unwrap();
    assert_eq!(
        decisions_count, 140,
        "35 quotes * 4 scenarios = 140 decisions"
    );

    let all_decisions = store.get_capital_decisions(None, None).await.unwrap();
    assert_eq!(all_decisions.len(), 140);
    for d in all_decisions {
        assert_eq!(d["evidence_version"], "v6");
        assert!(
            d["decision_at_ms"].as_u64().unwrap() >= d["knowledge_ready_at_ms"].as_u64().unwrap()
        );
    }
}

// =========================================================================
// PROBE C2:
// Simultaneous 100 vs 300 selection at same arrival timestamp
// =========================================================================
#[tokio::test]
async fn probe_c2_simultaneous_100_vs_300_selection() {
    let dir = tempdir().unwrap();
    let db_path = dir.path().join("c2.db");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();
    let run_id = "run-c2";
    store
        .record_run(run_id, "OBSERVATION", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1000, 1010)
        .await
        .unwrap();

    let ready_ms = 1010u64;
    let q100_id = "run-c2:route:100:100";
    let q100_amt = Amount::parse("100000000").unwrap();
    store
        .save_quote_sample(
            q100_id,
            None,
            run_id,
            "route",
            100,
            "100000000",
            "100050000",
            Some(50_000),
            Some("50000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            ready_ms,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    let q300_id = "run-c2:route:100:300";
    let q300_amt = Amount::parse("300000000").unwrap();
    store
        .save_quote_sample(
            q300_id,
            None,
            run_id,
            "route",
            100,
            "300000000",
            "300120000",
            Some(50_000),
            Some("120000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            ready_ms,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    let mut sched_100 = rh_ats::scheduler::CapitalScheduler::with_scenario(
        Amount::from_u64(100_000_000),
        "USDC",
        Some("sc-100".into()),
    );
    let mut sched_300 = rh_ats::scheduler::CapitalScheduler::with_scenario(
        Amount::from_u64(300_000_000),
        "USDC",
        Some("sc-300".into()),
    );

    let pools = vec!["0xpool".to_string()];

    // Scenario 100: q300 rejected by capital capacity; q100 accepted
    let dec_100_q300 = sched_100.evaluate_candidate(
        run_id,
        q300_id,
        "ep-1",
        100,
        &q300_amt,
        true,
        Some(120_000),
        ready_ms,
        ready_ms,
        1000,
        &pools,
    );
    assert_eq!(dec_100_q300.decision, "REJECTED");
    assert_eq!(dec_100_q300.reason, "CAPITAL_CAPACITY");

    let dec_100_q100 = sched_100.evaluate_candidate(
        run_id,
        q100_id,
        "ep-1",
        100,
        &q100_amt,
        true,
        Some(50_000),
        ready_ms,
        ready_ms,
        1000,
        &pools,
    );
    assert_eq!(dec_100_q100.decision, "SELECTED");
    assert_eq!(dec_100_q100.reason, "ACCEPTED");

    // Scenario 300: q300 accepted; q100 rejected
    let dec_300_q300 = sched_300.evaluate_candidate(
        run_id,
        q300_id,
        "ep-1",
        100,
        &q300_amt,
        true,
        Some(120_000),
        ready_ms,
        ready_ms,
        1000,
        &pools,
    );
    assert_eq!(dec_300_q300.decision, "SELECTED");
    assert_eq!(dec_300_q300.reason, "ACCEPTED");

    let dec_300_q100 = sched_300.evaluate_candidate(
        run_id,
        q100_id,
        "ep-1",
        100,
        &q100_amt,
        true,
        Some(50_000),
        ready_ms,
        ready_ms,
        1000,
        &pools,
    );
    assert_eq!(dec_300_q100.decision, "REJECTED");

    store
        .save_episode(
            "ep-1",
            run_id,
            "route",
            "USDC",
            "100000000",
            "UNSUPPORTED",
            None,
            None,
        )
        .await
        .unwrap();

    let sc_100 = sched_100.compute_scenario_metrics("sc-100", run_id, 1000, 2000, "FIXED_1000MS");
    store.save_capital_scenario(&sc_100).await.unwrap();

    let sc_300 = sched_300.compute_scenario_metrics("sc-300", run_id, 1000, 2000, "FIXED_1000MS");
    store.save_capital_scenario(&sc_300).await.unwrap();

    store
        .save_capital_event_v6(
            dec_100_q100.event_id.as_ref().unwrap(),
            run_id,
            "ep-1",
            "100000000",
            ready_ms,
            ready_ms + 1000,
            "USDC",
            "sc-100",
            q100_id,
            Some(ready_ms),
        )
        .await
        .unwrap();

    store
        .save_capital_event_v6(
            dec_300_q300.event_id.as_ref().unwrap(),
            run_id,
            "ep-1",
            "300000000",
            ready_ms,
            ready_ms + 1000,
            "USDC",
            "sc-300",
            q300_id,
            Some(ready_ms),
        )
        .await
        .unwrap();

    store.save_capital_decision(&dec_100_q300).await.unwrap();
    store.save_capital_decision(&dec_100_q100).await.unwrap();
    store.save_capital_decision(&dec_300_q300).await.unwrap();
    store.save_capital_decision(&dec_300_q100).await.unwrap();

    let decs_100 = store
        .get_capital_decisions(Some("sc-100"), None)
        .await
        .unwrap();
    assert_eq!(decs_100.len(), 2);
    let decs_300 = store
        .get_capital_decisions(Some("sc-300"), None)
        .await
        .unwrap();
    assert_eq!(decs_300.len(), 2);
}

// =========================================================================
// PROBE C3:
// Prefix invariance and immutable decision ledger (no update/delete)
// =========================================================================
#[tokio::test]
async fn probe_c3_prefix_invariance_and_immutability() {
    let dir = tempdir().unwrap();
    let db_path = dir.path().join("c3.db");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();
    let run_id = "run-c3";
    store
        .record_run(run_id, "OBSERVATION", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1000, 1010)
        .await
        .unwrap();

    let q1_id = "run-c3:route:100:100";
    let q1_amt = Amount::parse("100000000").unwrap();
    store
        .save_quote_sample(
            q1_id,
            None,
            run_id,
            "route",
            100,
            "100000000",
            "100010000",
            Some(50_000),
            Some("10000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1010,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    let mut sched = rh_ats::scheduler::CapitalScheduler::with_scenario(
        Amount::from_u64(100_000_000),
        "USDC",
        Some("sc-100".into()),
    );
    let pools = vec!["0xpool".to_string()];

    store
        .save_episode(
            "ep-1",
            run_id,
            "route",
            "USDC",
            "100000000",
            "UNSUPPORTED",
            None,
            None,
        )
        .await
        .unwrap();

    let sc = sched.compute_scenario_metrics("sc-100", run_id, 1000, 3000, "FIXED_1000MS");
    store.save_capital_scenario(&sc).await.unwrap();

    let d1 = sched.evaluate_candidate(
        run_id,
        q1_id,
        "ep-1",
        100,
        &q1_amt,
        true,
        Some(10_000),
        1010,
        1010,
        1000,
        &pools,
    );
    assert_eq!(d1.decision, "SELECTED");
    store
        .save_capital_event_v6(
            d1.event_id.as_ref().unwrap(),
            run_id,
            "ep-1",
            "100000000",
            1010,
            2010,
            "USDC",
            "sc-100",
            q1_id,
            Some(1010),
        )
        .await
        .unwrap();
    store.save_capital_decision(&d1).await.unwrap();

    // Future block 200 with huge profit
    let anchor2 = Anchor {
        chain_id: 4663,
        block_number: 200,
        block_hash: h(200),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor2, "DEMO_SYNTHETIC_REPLAY", 2000, 2010)
        .await
        .unwrap();
    let q2_id = "run-c3:route:200:100";
    store
        .save_quote_sample(
            q2_id,
            None,
            run_id,
            "route",
            200,
            "100000000",
            "105000000",
            Some(50_000),
            Some("5000000"),
            Some(&anchor2.anchor_id()),
            Some(&anchor2.block_hash),
            Some(2000),
            "DEMO_SYNTHETIC",
            2000,
            2000,
            2010,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    store
        .save_episode(
            "ep-2",
            run_id,
            "route",
            "USDC",
            "100000000",
            "UNSUPPORTED",
            None,
            None,
        )
        .await
        .unwrap();

    let d2 = sched.evaluate_candidate(
        run_id,
        q2_id,
        "ep-2",
        200,
        &q1_amt,
        true,
        Some(5_000_000),
        2010,
        2010,
        1000,
        &pools,
    );
    assert_eq!(d2.decision, "SELECTED");
    store
        .save_capital_event_v6(
            d2.event_id.as_ref().unwrap(),
            run_id,
            "ep-2",
            "100000000",
            2010,
            3010,
            "USDC",
            "sc-100",
            q2_id,
            Some(2010),
        )
        .await
        .unwrap();
    store.save_capital_decision(&d2).await.unwrap();

    // Prefix invariance check
    let recorded_d1 = store
        .get_capital_decisions(Some("sc-100"), Some(q1_id))
        .await
        .unwrap();
    assert_eq!(recorded_d1.len(), 1);
    assert_eq!(recorded_d1[0]["decision"], "SELECTED");
    assert_eq!(recorded_d1[0]["net_profit_raw"], "10000");

    // Immutability triggers: UPDATE and DELETE must fail
    let update_res = sqlx::query(
        "UPDATE capital_decision_ledger SET decision = 'REJECTED' WHERE decision_id = ?",
    )
    .bind(&d1.decision_id)
    .execute(store.pool())
    .await;
    assert!(update_res.is_err(), "Decision ledger cannot be updated");

    let delete_res = sqlx::query("DELETE FROM capital_decision_ledger WHERE decision_id = ?")
        .bind(&d1.decision_id)
        .execute(store.pool())
        .await;
    assert!(delete_res.is_err(), "Decision ledger cannot be deleted");
}

// =========================================================================
// PROBE C4:
// Knowledge ready gate and SQL trigger enforcement
// =========================================================================
#[tokio::test]
async fn probe_c4_knowledge_ready_gate_and_sql_enforcement() {
    let dir = tempdir().unwrap();
    let db_path = dir.path().join("c4.db");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();
    let run_id = "run-c4";
    store
        .record_run(run_id, "OBSERVATION", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1000, 2000)
        .await
        .unwrap();

    let q_id = "run-c4:route:100:100";
    let q_amt = Amount::parse("100000000").unwrap();
    store
        .save_quote_sample(
            q_id,
            None,
            run_id,
            "route",
            100,
            "100000000",
            "100010000",
            Some(50_000),
            Some("10000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            2000,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    let mut sched = rh_ats::scheduler::CapitalScheduler::with_scenario(
        Amount::from_u64(100_000_000),
        "USDC",
        Some("sc-100".into()),
    );
    let pools = vec!["0xpool".to_string()];

    // Rust scheduler gate: decision at 1999ms when ready is 2000ms -> KNOWLEDGE_NOT_READY
    let dec = sched.evaluate_candidate(
        run_id,
        q_id,
        "ep-1",
        100,
        &q_amt,
        true,
        Some(10_000),
        1999,
        2000,
        1000,
        &pools,
    );
    assert_eq!(dec.decision, "REJECTED");
    assert_eq!(dec.reason, "KNOWLEDGE_NOT_READY");

    // SQL trigger/check: decision_at_ms < knowledge_ready_at_ms must abort
    let sql_err = sqlx::query(
        "INSERT INTO capital_decision_ledger (
            decision_id, run_id, scenario_id, quote_sample_id, block_number,
            amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms,
            decision, reason, evidence_version, created_at_ms
        ) VALUES ('bad-dec', 'run-c4', 'sc-100', ?, 100, '100000000', '10000', 2000, 1999, 'SELECTED', 'ACCEPTED', 'v6', 1999)"
    )
    .bind(q_id)
    .execute(store.pool())
    .await;
    assert!(
        sql_err.is_err(),
        "SQL trigger/check must reject decision_at_ms < knowledge_ready_at_ms"
    );
}

// =========================================================================
// PROBE C5:
// Structured rejection reasons and controlled reason whitelist
// =========================================================================
#[tokio::test]
async fn probe_c5_structured_rejection_reasons_and_enum_enforcement() {
    let dir = tempdir().unwrap();
    let db_path = dir.path().join("c5.db");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();
    let run_id = "run-c5";
    store
        .record_run(run_id, "OBSERVATION", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1000, 1010)
        .await
        .unwrap();

    let mut sched = rh_ats::scheduler::CapitalScheduler::with_scenario(
        Amount::from_u64(100_000_000),
        "USDC",
        Some("sc-100".into()),
    );
    let pools = vec!["0xpool".to_string()];
    let amt_100 = Amount::parse("100000000").unwrap();

    let d_cost = sched.evaluate_candidate(
        run_id,
        "q-cost",
        "ep-1",
        100,
        &amt_100,
        false,
        Some(10_000),
        1010,
        1010,
        1000,
        &pools,
    );
    assert_eq!(d_cost.reason, "COST_UNKNOWN");

    let d_p_unk = sched.evaluate_candidate(
        run_id, "q-punk", "ep-1", 100, &amt_100, true, None, 1010, 1010, 1000, &pools,
    );
    assert_eq!(d_p_unk.reason, "PROFIT_UNKNOWN");

    let d_p_neg = sched.evaluate_candidate(
        run_id,
        "q-neg",
        "ep-1",
        100,
        &amt_100,
        true,
        Some(-100),
        1010,
        1010,
        1000,
        &pools,
    );
    assert_eq!(d_p_neg.reason, "NON_POSITIVE_NET_PROFIT");

    let d_ready = sched.evaluate_candidate(
        run_id,
        "q-ready",
        "ep-1",
        100,
        &amt_100,
        true,
        Some(10_000),
        1000,
        1010,
        1000,
        &pools,
    );
    assert_eq!(d_ready.reason, "KNOWLEDGE_NOT_READY");

    let amt_200 = Amount::parse("200000000").unwrap();
    let d_cap = sched.evaluate_candidate(
        run_id,
        "q-cap",
        "ep-1",
        100,
        &amt_200,
        true,
        Some(10_000),
        1010,
        1010,
        1000,
        &pools,
    );
    assert_eq!(d_cap.reason, "CAPITAL_CAPACITY");

    // Evaluating the rejected candidate a second time MUST return DUPLICATE_QUOTE
    let d_cap_dup = sched.evaluate_candidate(
        run_id,
        "q-cap",
        "ep-1",
        100,
        &amt_200,
        true,
        Some(10_000),
        1010,
        1010,
        1000,
        &pools,
    );
    assert_eq!(d_cap_dup.decision, "REJECTED");
    assert_eq!(d_cap_dup.reason, "DUPLICATE_QUOTE");

    let d_sel = sched.evaluate_candidate(
        run_id,
        "q-dup",
        "ep-1",
        100,
        &amt_100,
        true,
        Some(10_000),
        1010,
        1010,
        1000,
        &pools,
    );
    assert_eq!(d_sel.decision, "SELECTED");
    let d_dup = sched.evaluate_candidate(
        run_id,
        "q-dup",
        "ep-1",
        100,
        &amt_100,
        true,
        Some(10_000),
        1010,
        1010,
        1000,
        &pools,
    );
    assert_eq!(d_dup.reason, "DUPLICATE_QUOTE");

    let d_clk = sched.evaluate_candidate(
        run_id,
        "q-clk",
        "ep-1",
        100,
        &amt_100,
        true,
        Some(10_000),
        u64::MAX - 5,
        u64::MAX - 5,
        100,
        &pools,
    );
    assert_eq!(d_clk.reason, "CLOCK_OVERFLOW");

    let arbitrary_res = sqlx::query(
        "INSERT INTO capital_decision_ledger (
            decision_id, run_id, scenario_id, quote_sample_id, block_number,
            amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms,
            decision, reason, evidence_version, created_at_ms
        ) VALUES ('arb-1', 'run-c5', 'sc-100', 'q-foo', 100, '100000000', '10000', 1010, 1010, 'REJECTED', 'ARBITRARY_FOO', 'v6', 1010)"
    )
    .execute(store.pool())
    .await;
    assert!(
        arbitrary_res.is_err(),
        "SQL trigger must reject unsupported reason code"
    );
}

// =========================================================================
// PROBE C6:
// Event traceability to underlying quote sample
// =========================================================================
#[tokio::test]
async fn probe_c6_event_traceability_to_underlying_quote() {
    let dir = tempdir().unwrap();
    let db_path = dir.path().join("c6.db");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();
    let run_id = "run-c6";
    store
        .record_run(run_id, "OBSERVATION", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1000, 1010)
        .await
        .unwrap();

    let ep_id = "ep-c6-1";
    store
        .save_episode(ep_id, run_id, "route", "USDC", "100000000", "Q", None, None)
        .await
        .unwrap();

    let q_id = "run-c6:route:100:100";
    store
        .save_quote_sample(
            q_id,
            None,
            run_id,
            "route",
            100,
            "100000000",
            "100050000",
            Some(50_000),
            Some("50000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1010,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    let sched = rh_ats::scheduler::CapitalScheduler::with_scenario(
        Amount::from_u64(100_000_000),
        "USDC",
        Some("sc-100".into()),
    );
    let sc = sched.compute_scenario_metrics("sc-100", run_id, 1000, 10000, "FIXED_1000MS");
    store.save_capital_scenario(&sc).await.unwrap();

    let evt_id = "evt-c6-1";
    store
        .save_capital_event_v6(
            evt_id,
            run_id,
            ep_id,
            "100000000",
            1010,
            2010,
            "USDC",
            "sc-100",
            q_id,
            Some(1010),
        )
        .await
        .unwrap();

    let traceable = store.get_capital_event_with_quote(evt_id).await.unwrap();
    assert!(traceable.is_some());
    let t = traceable.unwrap();
    assert_eq!(t["event_id"], evt_id);
    assert_eq!(t["quote_sample_id"], q_id);
    assert_eq!(t["block_number"], 100);
    assert_eq!(t["quote_input_amount_raw"], "100000000");
    assert_eq!(t["quote_net_profit_raw"], "50000");
    assert_eq!(t["quote_anchor_id"], anchor.anchor_id());
    assert_eq!(t["quote_evidence_version"], "v6");
    assert_eq!(t["selected_at_ms"], 1010);
    assert_eq!(t["release_at_ms"], 2010);
}

// =========================================================================
// PROBE C7:
// Four scenarios produce observable differences across capital constraints
// =========================================================================
#[tokio::test]
async fn probe_c7_four_scenarios_observable_differences() {
    let dir = tempdir().unwrap();
    let db_path = dir.path().join("c7.db");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();
    let run_id = "run-c7";
    store
        .record_run(run_id, "OBSERVATION", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1000, 1010)
        .await
        .unwrap();
    let ep_id = "ep-c7";
    store
        .save_episode(ep_id, run_id, "route", "USDC", "100000000", "Q", None, None)
        .await
        .unwrap();

    let caps = [100u64, 300, 500, 1000];
    let mut scheds: Vec<(u64, String, rh_ats::scheduler::CapitalScheduler)> = caps
        .iter()
        .map(|&c| {
            (
                c,
                format!("sc-{}", c),
                rh_ats::scheduler::CapitalScheduler::with_scenario(
                    Amount::from_u64(c * 1_000_000),
                    "USDC",
                    Some(format!("sc-{}", c)),
                ),
            )
        })
        .collect();

    let sizes = [100u64, 300, 500, 1000];
    for &sz in &sizes {
        let q_id = format!("run-c7:route:100:{}", sz);
        let amt_raw = (sz * 1_000_000).to_string();
        let profit = (sz as i128) * 1000;
        store
            .save_quote_sample(
                &q_id,
                None,
                run_id,
                "route",
                100,
                &amt_raw,
                &((sz * 1_000_000 + 100).to_string()),
                Some(50_000),
                Some(&profit.to_string()),
                Some(&anchor.anchor_id()),
                Some(&anchor.block_hash),
                Some(1000),
                "DEMO_SYNTHETIC",
                1000,
                1000,
                1010,
                "DEMO_SYNTHETIC_REPLAY",
                "12ms_BLOCK_TICK",
                Some(0),
            )
            .await
            .unwrap();
    }

    for (_cap, _sc_id, sched) in &mut scheds {
        for &sz in &[1000u64, 500, 300, 100] {
            let q_id = format!("run-c7:route:100:{}", sz);
            let amt = Amount::parse(&(sz * 1_000_000).to_string()).unwrap();
            let profit = (sz as i128) * 1000;
            sched.evaluate_candidate(
                run_id,
                &q_id,
                ep_id,
                100,
                &amt,
                true,
                Some(profit),
                1010,
                1010,
                1000,
                &["0xpool".into()],
            );
        }
    }

    let events_100 = scheds[0].2.events();
    let events_300 = scheds[1].2.events();
    let events_500 = scheds[2].2.events();
    let events_1000 = scheds[3].2.events();

    assert_eq!(events_100.len(), 1);
    assert_eq!(events_100[0].amount_in.0, Amount::from_u64(100_000_000).0);

    assert_eq!(events_300.len(), 1);
    assert_eq!(events_300[0].amount_in.0, Amount::from_u64(300_000_000).0);

    assert_eq!(events_500.len(), 1);
    assert_eq!(events_500[0].amount_in.0, Amount::from_u64(500_000_000).0);

    assert_eq!(events_1000.len(), 1);
    assert_eq!(
        events_1000[0].amount_in.0,
        Amount::from_u64(1_000_000_000).0
    );
}

// =========================================================================
// PROBE C8:
// Replay idempotency and decision ledger conflict detection
// =========================================================================
#[tokio::test]
async fn probe_c8_replay_idempotency_and_ledger_integrity() {
    let dir = tempdir().unwrap();
    let db_path = dir.path().join("c8.db");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();
    let run_id = "run-c8";
    store
        .record_run(run_id, "OBSERVATION", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1000, 1010)
        .await
        .unwrap();
    let q_id = "run-c8:route:100:100";
    store
        .save_quote_sample(
            q_id,
            None,
            run_id,
            "route",
            100,
            "100000000",
            "100050000",
            Some(50_000),
            Some("50000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1010,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    store
        .save_episode(
            "ep-c8",
            run_id,
            "route",
            "USDC",
            "100000000",
            "UNSUPPORTED",
            None,
            None,
        )
        .await
        .unwrap();

    let sched = rh_ats::scheduler::CapitalScheduler::with_scenario(
        Amount::from_u64(100_000_000),
        "USDC",
        Some("sc-100".into()),
    );
    let sc = sched.compute_scenario_metrics("sc-100", run_id, 1000, 2000, "FIXED_1000MS");
    store.save_capital_scenario(&sc).await.unwrap();

    store
        .save_capital_event_v6(
            "evt-c8",
            run_id,
            "ep-c8",
            "100000000",
            1010,
            2010,
            "USDC",
            "sc-100",
            q_id,
            Some(1010),
        )
        .await
        .unwrap();

    let rec = rh_ats::scheduler::CapitalDecisionRecord {
        decision_id: "dec-c8".into(),
        run_id: run_id.into(),
        scenario_id: "sc-100".into(),
        quote_sample_id: q_id.into(),
        block_number: 100,
        amount_in_raw: "100000000".into(),
        net_profit_raw: Some("50000".into()),
        knowledge_ready_at_ms: 1010,
        decision_at_ms: 1010,
        decision: "SELECTED".into(),
        reason: "ACCEPTED".into(),
        event_id: Some("evt-c8".into()),
        evidence_version: "v6".into(),
        created_at_ms: 1010,
    };

    store.save_capital_decision(&rec).await.unwrap();
    assert_eq!(
        store
            .count_capital_decisions(Some(run_id), None)
            .await
            .unwrap(),
        1
    );

    let res2 = store.save_capital_decision(&rec).await;
    assert!(res2.is_ok(), "Idempotent re-save must succeed");
    assert_eq!(
        store
            .count_capital_decisions(Some(run_id), None)
            .await
            .unwrap(),
        1
    );

    let mut rec_conflict = rec.clone();
    rec_conflict.decision = "REJECTED".into();
    rec_conflict.reason = "CAPITAL_CAPACITY".into();
    rec_conflict.event_id = None;
    let res_conflict = store.save_capital_decision(&rec_conflict).await;
    assert!(res_conflict.is_err(), "Conflicting re-save must reject");
}

// =========================================================================
// PROBE C9:
// Adversarial Direct SQL and Store Ledger Rejections (Work Package C Hardening)
// =========================================================================
#[tokio::test]
async fn probe_c9_adversarial_direct_sql_and_store_ledger_rejections() {
    let dir = tempdir().unwrap();
    let db_path = dir.path().join("c9.db");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();
    let run_id = "run-c9";
    store
        .record_run(run_id, "OBSERVATION", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1000, 1010)
        .await
        .unwrap();

    let q_id = "run-c9:route:100:100";
    store
        .save_quote_sample(
            q_id,
            None,
            run_id,
            "route",
            100,
            "100000000",
            "100050000",
            Some(50_000),
            Some("50000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1010,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    // Quote with NULL profit
    let q_null_id = "run-c9:route:100:50";
    store
        .save_quote_sample(
            q_null_id,
            None,
            run_id,
            "route",
            100,
            "50000000",
            "50000000",
            None,
            None,
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1010,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    store
        .save_episode(
            "ep-c9",
            run_id,
            "route",
            "USDC",
            "100000000",
            "UNSUPPORTED",
            None,
            None,
        )
        .await
        .unwrap();

    let sched_100 = rh_ats::scheduler::CapitalScheduler::with_scenario(
        Amount::from_u64(100_000_000),
        "USDC",
        Some("sc-100".into()),
    );
    let sc_100 = sched_100.compute_scenario_metrics("sc-100", run_id, 1000, 2000, "FIXED_1000MS");
    store.save_capital_scenario(&sc_100).await.unwrap();

    let sched_300 = rh_ats::scheduler::CapitalScheduler::with_scenario(
        Amount::from_u64(300_000_000),
        "USDC",
        Some("sc-300".into()),
    );
    let sc_300 = sched_300.compute_scenario_metrics("sc-300", run_id, 1000, 2000, "FIXED_1000MS");
    store.save_capital_scenario(&sc_300).await.unwrap();

    store
        .save_capital_event_v6(
            "evt-c9-val",
            run_id,
            "ep-c9",
            "100000000",
            1010,
            2010,
            "USDC",
            "sc-100",
            q_id,
            Some(1010),
        )
        .await
        .unwrap();

    // Other scenario event
    store
        .save_capital_event_v6(
            "evt-c9-sc300",
            run_id,
            "ep-c9",
            "100000000",
            1010,
            2010,
            "USDC",
            "sc-300",
            q_id,
            Some(1010),
        )
        .await
        .unwrap();

    let pool = store.pool();

    // 1. INVALID_EVIDENCE_VERSION
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, evidence_version, created_at_ms)
         VALUES ('d1', 'run-c9', 'sc-100', 'run-c9:route:100:100', 100, '100000000', '50000', 1010, 1010, 'REJECTED', 'CAPITAL_CAPACITY', 'v5', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("INVALID_EVIDENCE_VERSION")
    );

    // 2. INVALID_QUOTE_EVIDENCE
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, evidence_version, created_at_ms)
         VALUES ('d2', 'run-c9', 'sc-100', 'run-c9:route:100:nonexistent', 100, '100000000', '50000', 1010, 1010, 'REJECTED', 'CAPITAL_CAPACITY', 'v6', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("INVALID_QUOTE_EVIDENCE")
    );

    // 3. DECISION_RUN_MISMATCH
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, evidence_version, created_at_ms)
         VALUES ('d3', 'run-other', 'sc-100', 'run-c9:route:100:100', 100, '100000000', '50000', 1010, 1010, 'REJECTED', 'CAPITAL_CAPACITY', 'v6', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("DECISION_RUN_MISMATCH")
    );

    // 4. DECISION_BLOCK_MISMATCH
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, evidence_version, created_at_ms)
         VALUES ('d4', 'run-c9', 'sc-100', 'run-c9:route:100:100', 999, '100000000', '50000', 1010, 1010, 'REJECTED', 'CAPITAL_CAPACITY', 'v6', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("DECISION_BLOCK_MISMATCH")
    );

    // 5. DECISION_AMOUNT_MISMATCH
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, evidence_version, created_at_ms)
         VALUES ('d5', 'run-c9', 'sc-100', 'run-c9:route:100:100', 100, '999999999', '50000', 1010, 1010, 'REJECTED', 'CAPITAL_CAPACITY', 'v6', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("DECISION_AMOUNT_MISMATCH")
    );

    // 6. DECISION_PROFIT_MISMATCH (mismatched value)
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, evidence_version, created_at_ms)
         VALUES ('d6', 'run-c9', 'sc-100', 'run-c9:route:100:100', 100, '100000000', '99999', 1010, 1010, 'REJECTED', 'CAPITAL_CAPACITY', 'v6', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("DECISION_PROFIT_MISMATCH")
    );

    // 7. DECISION_PROFIT_MISMATCH (NULL asymmetry: decision is NULL, quote is 50000)
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, evidence_version, created_at_ms)
         VALUES ('d7', 'run-c9', 'sc-100', 'run-c9:route:100:100', 100, '100000000', NULL, 1010, 1010, 'REJECTED', 'CAPITAL_CAPACITY', 'v6', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("DECISION_PROFIT_MISMATCH")
    );

    // 8. DECISION_PROFIT_MISMATCH (NULL asymmetry: decision is 1000, quote is NULL)
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, evidence_version, created_at_ms)
         VALUES ('d8', 'run-c9', 'sc-100', 'run-c9:route:100:50', 100, '50000000', '1000', 1010, 1010, 'REJECTED', 'CAPITAL_CAPACITY', 'v6', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("DECISION_PROFIT_MISMATCH")
    );

    // 9. DECISION_READY_MISMATCH
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, evidence_version, created_at_ms)
         VALUES ('d9', 'run-c9', 'sc-100', 'run-c9:route:100:100', 100, '100000000', '50000', 9999, 9999, 'REJECTED', 'CAPITAL_CAPACITY', 'v6', 9999)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("DECISION_READY_MISMATCH")
    );

    // 10. DECISION_BEFORE_KNOWLEDGE_READY
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, evidence_version, created_at_ms)
         VALUES ('d10', 'run-c9', 'sc-100', 'run-c9:route:100:100', 100, '100000000', '50000', 1010, 1009, 'REJECTED', 'CAPITAL_CAPACITY', 'v6', 1009)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("DECISION_BEFORE_KNOWLEDGE_READY")
    );

    // 11. SELECTED_DECISION_MISSING_OR_MISMATCHED_EVENT: event_id IS NULL
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, event_id, evidence_version, created_at_ms)
         VALUES ('d11', 'run-c9', 'sc-100', 'run-c9:route:100:100', 100, '100000000', '50000', 1010, 1010, 'SELECTED', 'ACCEPTED', NULL, 'v6', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("SELECTED_DECISION_MISSING_OR_MISMATCHED_EVENT")
    );

    // 12. SELECTED_DECISION_MISSING_OR_MISMATCHED_EVENT: non-existent event_id
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, event_id, evidence_version, created_at_ms)
         VALUES ('d12', 'run-c9', 'sc-100', 'run-c9:route:100:100', 100, '100000000', '50000', 1010, 1010, 'SELECTED', 'ACCEPTED', 'evt-nonexistent', 'v6', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("SELECTED_DECISION_MISSING_OR_MISMATCHED_EVENT")
    );

    // 13. SELECTED_DECISION_MISSING_OR_MISMATCHED_EVENT: event belonging to different scenario (sc-300)
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, event_id, evidence_version, created_at_ms)
         VALUES ('d13', 'run-c9', 'sc-100', 'run-c9:route:100:100', 100, '100000000', '50000', 1010, 1010, 'SELECTED', 'ACCEPTED', 'evt-c9-sc300', 'v6', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("SELECTED_DECISION_MISSING_OR_MISMATCHED_EVENT")
    );

    // 14. REJECTED_DECISION_MUST_NOT_HAVE_EVENT: rejected decision with non-NULL event_id
    let res = sqlx::query(
        "INSERT INTO capital_decision_ledger (decision_id, run_id, scenario_id, quote_sample_id, block_number, amount_in_raw, net_profit_raw, knowledge_ready_at_ms, decision_at_ms, decision, reason, event_id, evidence_version, created_at_ms)
         VALUES ('d14', 'run-c9', 'sc-100', 'run-c9:route:100:100', 100, '100000000', '50000', 1010, 1010, 'REJECTED', 'CAPITAL_CAPACITY', 'evt-c9-val', 'v6', 1010)"
    ).execute(pool).await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("REJECTED_DECISION_MUST_NOT_HAVE_EVENT")
    );

    // 15. Store API error mapping: save_capital_decision mapped correctly to AtsError::Unsupported
    let base_bad_rec = rh_ats::scheduler::CapitalDecisionRecord {
        decision_id: "store-bad-1".into(),
        run_id: run_id.into(),
        scenario_id: "sc-100".into(),
        quote_sample_id: q_id.into(),
        block_number: 100,
        amount_in_raw: "100000000".into(),
        net_profit_raw: Some("50000".into()),
        knowledge_ready_at_ms: 1010,
        decision_at_ms: 1010,
        decision: "SELECTED".into(),
        reason: "ACCEPTED".into(),
        event_id: None, // Missing event for SELECTED
        evidence_version: "v6".into(),
        created_at_ms: 1010,
    };
    let err = store
        .save_capital_decision(&base_bad_rec)
        .await
        .unwrap_err();
    match err {
        rh_ats::AtsError::Unsupported(msg) => {
            assert_eq!(msg, "SELECTED_DECISION_MISSING_OR_MISMATCHED_EVENT");
        }
        other => panic!("Expected AtsError::Unsupported, got: {:?}", other),
    }

    // 16. Valid SELECTED record succeeds
    let mut valid_sel = base_bad_rec.clone();
    valid_sel.decision_id = "store-val-sel".into();
    valid_sel.event_id = Some("evt-c9-val".into());
    assert!(store.save_capital_decision(&valid_sel).await.is_ok());

    // 17. Valid REJECTED record with NULL profit quote succeeds
    let valid_rej = rh_ats::scheduler::CapitalDecisionRecord {
        decision_id: "store-val-rej".into(),
        run_id: run_id.into(),
        scenario_id: "sc-100".into(),
        quote_sample_id: q_null_id.into(),
        block_number: 100,
        amount_in_raw: "50000000".into(),
        net_profit_raw: None,
        knowledge_ready_at_ms: 1010,
        decision_at_ms: 1010,
        decision: "REJECTED".into(),
        reason: "PROFIT_UNKNOWN".into(),
        event_id: None,
        evidence_version: "v6".into(),
        created_at_ms: 1010,
    };
    assert!(store.save_capital_decision(&valid_rej).await.is_ok());
}

#[tokio::test]
async fn test_adversarial_save_capital_decision_all_14_fields_tamper_rejected() {
    let temp_db = tempfile::NamedTempFile::new().unwrap();
    let store = Store::open(temp_db.path().to_str().unwrap(), false)
        .await
        .unwrap();
    let run_id = "run-tamper";
    let q_id = "run-tamper:route:100:100";

    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC", 1000, 1010)
        .await
        .unwrap();

    store
        .save_quote_sample(
            q_id,
            None,
            run_id,
            "route",
            100,
            "100000000",
            "100050000",
            Some(50000),
            Some("50000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1010,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    let sc_rec = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: "sc-tamper".into(),
        run_id: run_id.into(),
        base_token_address: "USDC".into(),
        initial_capital_raw: "100000000".into(),
        lock_model: "FULL_CYCLE".into(),
        turnover_total: None,
        turnover_per_day: None,
        capital_utilization_amount_time: None,
        time_idle_no_position_ms: None,
        scheduled_count: 0,
        completed_count: 0,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".into(),
        completed_input_raw: "0".into(),
        conflict_count: 0,
        observed_ms: 0,
        status: "INCOMPLETE".into(),
    };
    store.save_capital_scenario(&sc_rec).await.unwrap();

    store
        .save_episode(
            "ep-tamper",
            run_id,
            "route",
            "USDC",
            "0",
            "UNSUPPORTED",
            None,
            None,
        )
        .await
        .unwrap();

    store
        .save_capital_event_v6(
            "evt-tamper",
            run_id,
            "ep-tamper",
            "100000000",
            1010,
            2010,
            "USDC",
            "sc-tamper",
            q_id,
            Some(1010),
        )
        .await
        .unwrap();

    let base_rec = rh_ats::scheduler::CapitalDecisionRecord {
        decision_id: "dec-orig".into(),
        run_id: run_id.into(),
        scenario_id: "sc-tamper".into(),
        quote_sample_id: q_id.into(),
        block_number: 100,
        amount_in_raw: "100000000".into(),
        net_profit_raw: Some("50000".into()),
        knowledge_ready_at_ms: 1010,
        decision_at_ms: 1010,
        decision: "SELECTED".into(),
        reason: "ACCEPTED".into(),
        event_id: Some("evt-tamper".into()),
        evidence_version: "v6".into(),
        created_at_ms: 1010,
    };

    // First save: succeeds
    assert!(store.save_capital_decision(&base_rec).await.is_ok());

    // Idempotent re-save: succeeds
    assert!(store.save_capital_decision(&base_rec).await.is_ok());

    // Mutate decision_id -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.decision_id = "dec-tampered".into();
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Mutate run_id -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.run_id = "run-tampered".into();
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Mutate block_number -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.block_number = 999;
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Mutate amount_in_raw -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.amount_in_raw = "999999999".into();
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Mutate net_profit_raw -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.net_profit_raw = Some("999999".into());
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Mutate knowledge_ready_at_ms -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.knowledge_ready_at_ms = 1005;
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Mutate decision_at_ms -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.decision_at_ms = 1015;
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Mutate decision -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.decision = "REJECTED".into();
    bad.event_id = None;
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Mutate reason -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.reason = "TAMPERED_REASON".into();
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Mutate event_id -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.event_id = Some("evt-other".into());
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Mutate evidence_version -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.evidence_version = "v7".into();
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Mutate created_at_ms -> DECISION_LEDGER_CONFLICT
    let mut bad = base_rec.clone();
    bad.created_at_ms = 9999;
    let err = store.save_capital_decision(&bad).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: DECISION_LEDGER_CONFLICT");

    // Clock overflow: u64::MAX in timestamps -> CLOCK_OVERFLOW
    let mut overflow = base_rec.clone();
    overflow.quote_sample_id = "run-tamper:route:100:overflow".into();
    overflow.knowledge_ready_at_ms = u64::MAX;
    let err = store.save_capital_decision(&overflow).await.unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: CLOCK_OVERFLOW");
}

#[tokio::test]
async fn test_adversarial_curve_direct_sql_ok_c_requires_boundary_and_timing() {
    let temp_db = tempfile::NamedTempFile::new().unwrap();
    let store = Store::open(temp_db.path().to_str().unwrap(), false)
        .await
        .unwrap();
    let run_id = "run-curve-adv";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC", 1000, 1010)
        .await
        .unwrap();

    let ep_id = "ep-curve-adv";
    store
        .save_episode(
            ep_id,
            run_id,
            "route",
            "USDC",
            "0",
            "UNSUPPORTED",
            None,
            None,
        )
        .await
        .unwrap();

    let pool = store.pool();
    let aid = anchor.anchor_id();

    // 1. Insert OK C curve point WITHOUT boundary proof -> BOUNDARY_UNPROVEN
    let res = sqlx::query(
        "INSERT INTO curve_points (
            episode_id, view, horizon_ms, status, reason, gap_code, source_provenance,
            profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms,
            received_at_ms, knowledge_ready_at_ms, reconstructed_at_ms, timing_uncertainty_ms,
            source_resolution, boot_id, evidence_version
        ) VALUES (
            'ep-curve-adv', 'C', 100, 'OK', NULL, NULL, 'DEMO_SYNTHETIC',
            '50000', '50000', ?, 1100, 1000,
            1000, 1010, 1010, 0,
            '12ms_BLOCK_TICK', 'boot-1', 'v6'
        )",
    )
    .bind(&aid)
    .execute(pool)
    .await;
    let err = res.expect_err("OK C curve point must require boundary proof");
    assert!(
        err.to_string().contains("BOUNDARY_UNPROVEN"),
        "Expected BOUNDARY_UNPROVEN, got: {}",
        err
    );

    // 2. Insert OK curve point where received_at_ms < anchor.received_at_ms -> ANCHOR_TIMING_MISMATCH
    let res = sqlx::query(
        "INSERT INTO curve_points (
            episode_id, view, horizon_ms, status, reason, gap_code, source_provenance,
            profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms,
            received_at_ms, knowledge_ready_at_ms, reconstructed_at_ms, timing_uncertainty_ms,
            source_resolution, boot_id, boundary_block_number, boundary_block_hash,
            boundary_complete_prefix, boundary_covered_through_ms, boundary_source_agreement, evidence_version
        ) VALUES (
            'ep-curve-adv', 'C', 100, 'OK', NULL, NULL, 'DEMO_SYNTHETIC',
            '50000', '50000', ?, 1100, 900,
            900, 1010, 1010, 0,
            '12ms_BLOCK_TICK', 'boot-1', 100, ?,
            1, 1150, 'DEMO_SYNTHETIC', 'v6'
        )",
    )
    .bind(&aid)
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("ANCHOR_TIMING_MISMATCH"),
        "Curve point cannot have received_at_ms before anchor received_at_ms"
    );

    // 3. Insert OK curve point where knowledge_ready_at_ms < anchor.knowledge_ready_at_ms -> ANCHOR_TIMING_MISMATCH
    let res = sqlx::query(
        "INSERT INTO curve_points (
            episode_id, view, horizon_ms, status, reason, gap_code, source_provenance,
            profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms,
            received_at_ms, knowledge_ready_at_ms, reconstructed_at_ms, timing_uncertainty_ms,
            source_resolution, boot_id, boundary_block_number, boundary_block_hash,
            boundary_complete_prefix, boundary_covered_through_ms, boundary_source_agreement, evidence_version
        ) VALUES (
            'ep-curve-adv', 'C', 100, 'OK', NULL, NULL, 'DEMO_SYNTHETIC',
            '50000', '50000', ?, 1100, 1000,
            1000, 1005, 1010, 0,
            '12ms_BLOCK_TICK', 'boot-1', 100, ?,
            1, 1150, 'DEMO_SYNTHETIC', 'v6'
        )",
    )
    .bind(&aid)
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("ANCHOR_TIMING_MISMATCH"),
        "Curve point cannot have knowledge_ready_ms before anchor knowledge_ready_at_ms"
    );
}

#[tokio::test]
async fn test_adversarial_observation_ledger_direct_sql_validation() {
    let temp_db = tempfile::NamedTempFile::new().unwrap();
    let store = Store::open(temp_db.path().to_str().unwrap(), false)
        .await
        .unwrap();
    let run_id = "run-obs-adv";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let h100 = h(100);

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h100.clone(),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1000, 1010)
        .await
        .unwrap();

    let pool = store.pool();
    let aid = anchor.anchor_id();

    // 1. INVALID_EVIDENCE_VERSION (v5 instead of v6)
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 100, 1000, 'POSITIVE', 'digest-1',
            ?, ?, 1, 'DEMO_SYNTHETIC_REPLAY', 'v5'
        )",
    )
    .bind(&aid)
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("INVALID_EVIDENCE_VERSION")
    );

    // 2. UNVERIFIED_STATE_ANCHOR (non-existent anchor)
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 100, 1000, 'POSITIVE', 'digest-2',
            '4663:100:nonexistent', ?, 1, 'DEMO_SYNTHETIC_REPLAY', 'v6'
        )",
    )
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("UNVERIFIED_STATE_ANCHOR")
    );

    // 3. CROSS_BLOCK_ANCHOR (anchor block != observation block)
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 200, 1000, 'POSITIVE', 'digest-3',
            ?, ?, 1, 'DEMO_SYNTHETIC_REPLAY', 'v6'
        )",
    )
    .bind(&aid)
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(res.unwrap_err().to_string().contains("CROSS_BLOCK_ANCHOR"));

    // 4. BOUNDARY_HASH_MISMATCH (mismatched block hash)
    let wrong_hash = h(999);
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 100, 1000, 'POSITIVE', 'digest-4',
            ?, ?, 1, 'DEMO_SYNTHETIC_REPLAY', 'v6'
        )",
    )
    .bind(&aid)
    .bind(&wrong_hash)
    .execute(pool)
    .await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("BOUNDARY_HASH_MISMATCH")
    );

    // 5. INCOMPLETE_PREFIX (complete_prefix = 0)
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 100, 1000, 'POSITIVE', 'digest-5',
            ?, ?, 0, 'DEMO_SYNTHETIC_REPLAY', 'v6'
        )",
    )
    .bind(&aid)
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(res.unwrap_err().to_string().contains("INCOMPLETE_PREFIX"));

    // 6. SOURCE_AGREEMENT_MISMATCH (agreement != anchor source_provenance)
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 100, 1000, 'POSITIVE', 'digest-6',
            ?, ?, 1, 'WRONG_SOURCE', 'v6'
        )",
    )
    .bind(&aid)
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("SOURCE_AGREEMENT_MISMATCH")
    );

    // 7. Adversarial Direct-SQL: POSITIVE with NULL anchor_id must be aborted
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 100, 1000, 'POSITIVE', 'digest-7',
            NULL, ?, 1, 'DEMO_SYNTHETIC_REPLAY', 'v6'
        )",
    )
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("UNVERIFIED_STATE_ANCHOR")
    );

    // 8. Adversarial Direct-SQL: POSITIVE with NULL block_hash must be aborted
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 100, 1000, 'POSITIVE', 'digest-8',
            ?, NULL, 1, 'DEMO_SYNTHETIC_REPLAY', 'v6'
        )",
    )
    .bind(&aid)
    .execute(pool)
    .await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("BOUNDARY_HASH_MISMATCH")
    );

    // 9. Adversarial Direct-SQL: POSITIVE with NULL complete_prefix must be aborted
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 100, 1000, 'POSITIVE', 'digest-9',
            ?, ?, NULL, 'DEMO_SYNTHETIC_REPLAY', 'v6'
        )",
    )
    .bind(&aid)
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(res.unwrap_err().to_string().contains("INCOMPLETE_PREFIX"));

    // 10. Adversarial Direct-SQL: POSITIVE with NULL source_provenance must be aborted
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 100, 1000, 'POSITIVE', 'digest-10',
            ?, ?, 1, NULL, 'v6'
        )",
    )
    .bind(&aid)
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("SOURCE_AGREEMENT_MISMATCH")
    );

    // 11. Adversarial Direct-SQL: COMPLETE_NONPOSITIVE with NULL anchor_id must be aborted
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 100, 1000, 'COMPLETE_NONPOSITIVE', 'digest-11',
            NULL, ?, 1, 'DEMO_SYNTHETIC_REPLAY', 'v6'
        )",
    )
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(
        res.unwrap_err()
            .to_string()
            .contains("UNVERIFIED_STATE_ANCHOR")
    );

    // 12. Adversarial Direct-SQL: COMPLETE_NONPOSITIVE with complete_prefix = 0 must be aborted
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 100, 1000, 'COMPLETE_NONPOSITIVE', 'digest-12',
            ?, ?, 0, 'DEMO_SYNTHETIC_REPLAY', 'v6'
        )",
    )
    .bind(&aid)
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(res.unwrap_err().to_string().contains("INCOMPLETE_PREFIX"));

    // 13. Legitimate INCOMPLETE with gap allows NULL anchor fields
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 300, 1000, 'INCOMPLETE', 'digest-inc-null',
            NULL, NULL, NULL, NULL, 'v6'
        )",
    )
    .execute(pool)
    .await;
    assert!(
        res.is_ok(),
        "INCOMPLETE with null anchor fields must be accepted"
    );

    // 14. INCOMPLETE with mismatched anchor must still be rejected
    let res = sqlx::query(
        "INSERT INTO opportunity_observation_ledger (
            run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest,
            anchor_id, block_hash, complete_prefix, source_provenance, evidence_version
        ) VALUES (
            'run-obs-adv', 'route', 301, 1000, 'INCOMPLETE', 'digest-inc-mismatch',
            ?, ?, 1, 'DEMO_SYNTHETIC_REPLAY', 'v6'
        )",
    )
    .bind(&aid) // anchor 100, block 301
    .bind(h(100))
    .execute(pool)
    .await;
    assert!(res.unwrap_err().to_string().contains("CROSS_BLOCK_ANCHOR"));
}

#[tokio::test]
async fn test_observation_evidence_explicit_field_validation_and_multi_anchor() {
    let temp_db = tempfile::NamedTempFile::new().unwrap();
    let store = Store::open(temp_db.path().to_str().unwrap(), false)
        .await
        .unwrap();
    let run_id = "run-obs-val";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let anchor1 = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor1, "DEMO_SYNTHETIC", 1000, 1010)
        .await
        .unwrap();

    let anchor2 = Anchor {
        chain_id: 4663,
        block_number: 101,
        block_hash: h(101),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor2, "DEMO_SYNTHETIC", 1000, 1010)
        .await
        .unwrap();

    // 1. Multi-anchor mixing in same observation batch -> CROSS_BLOCK_ANCHOR
    let aid1 = anchor1.anchor_id();
    let aid2 = anchor2.anchor_id();
    let mixed_evidences = vec![
        OpportunityObservationEvidence::with_provenance(
            Some("1000"),
            true,
            true,
            Some(&aid1),
            Some(&anchor1.block_hash),
            Some(100),
            Some(true),
            Some("DEMO_SYNTHETIC"),
        ),
        OpportunityObservationEvidence::with_provenance(
            Some("2000"),
            true,
            true,
            Some(&aid2),
            Some(&anchor2.block_hash),
            Some(101),
            Some(true),
            Some("DEMO_SYNTHETIC"),
        ),
    ];
    let err = store
        .process_opportunity_observation(run_id, "route", 100, 1000, &mixed_evidences)
        .await
        .unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: CROSS_BLOCK_ANCHOR");

    // 2. Conflicting explicit block number -> CROSS_BLOCK_ANCHOR
    let conflict_block_evidences = vec![OpportunityObservationEvidence::with_provenance(
        Some("1000"),
        true,
        true,
        Some(&aid1),
        Some(&anchor1.block_hash),
        Some(999), // Contradicts anchor1's block_number 100
        Some(true),
        Some("DEMO_SYNTHETIC"),
    )];
    let err = store
        .process_opportunity_observation(run_id, "route", 100, 1000, &conflict_block_evidences)
        .await
        .unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: CROSS_BLOCK_ANCHOR");

    // 3. Conflicting explicit source provenance -> SOURCE_AGREEMENT_MISMATCH
    let conflict_source_evidences = vec![OpportunityObservationEvidence::with_provenance(
        Some("1000"),
        true,
        true,
        Some(&aid1),
        Some(&anchor1.block_hash),
        Some(100),
        Some(true),
        Some("CONTRADICTING_SOURCE"), // Contradicts anchor1's source DEMO_SYNTHETIC
    )];
    let err = store
        .process_opportunity_observation(run_id, "route", 100, 1000, &conflict_source_evidences)
        .await
        .unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: SOURCE_AGREEMENT_MISMATCH");

    // 4. Same block, two complete evidences citing different state anchors (same block 100, different block_hash) -> EVIDENCE_CONFLICT
    let anchor1_alt = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(9999),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor1_alt, "DEMO_SYNTHETIC", 1000, 1010)
        .await
        .unwrap();
    let aid1_alt = anchor1_alt.anchor_id();

    let conflict_same_block_anchors = vec![
        OpportunityObservationEvidence::with_provenance(
            Some("1000"),
            true,
            true,
            Some(&aid1),
            Some(&anchor1.block_hash),
            Some(100),
            Some(true),
            Some("DEMO_SYNTHETIC"),
        ),
        OpportunityObservationEvidence::with_provenance(
            Some("2000"),
            true,
            true,
            Some(&aid1_alt),
            Some(&anchor1_alt.block_hash),
            Some(100),
            Some(true),
            Some("DEMO_SYNTHETIC"),
        ),
    ];
    let err = store
        .process_opportunity_observation(run_id, "route", 100, 1000, &conflict_same_block_anchors)
        .await
        .unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: EVIDENCE_CONFLICT");

    // 5. Same block, two complete evidences citing different state anchors with different source agreements -> EVIDENCE_CONFLICT
    let anchor1_alt_src = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(8888),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor1_alt_src, "ALT_SOURCE", 1000, 1010)
        .await
        .unwrap();
    let aid1_alt_src = anchor1_alt_src.anchor_id();

    let conflict_source_same_block = vec![
        OpportunityObservationEvidence::with_provenance(
            Some("1000"),
            true,
            true,
            Some(&aid1),
            Some(&anchor1.block_hash),
            Some(100),
            Some(true),
            Some("DEMO_SYNTHETIC"),
        ),
        OpportunityObservationEvidence::with_provenance(
            Some("2000"),
            true,
            true,
            Some(&aid1_alt_src),
            Some(&anchor1_alt_src.block_hash),
            Some(100),
            Some(true),
            Some("ALT_SOURCE"),
        ),
    ];
    let err = store
        .process_opportunity_observation(run_id, "route", 100, 1000, &conflict_source_same_block)
        .await
        .unwrap_err();
    assert_eq!(err.to_string(), "UNSUPPORTED: EVIDENCE_CONFLICT");
}

#[tokio::test]
async fn test_scheduler_duplicate_evaluation_ledger_preservation() {
    let temp_db = tempfile::NamedTempFile::new().unwrap();
    let store = Store::open(temp_db.path().to_str().unwrap(), false)
        .await
        .unwrap();
    let run_id = "run-sched-dup";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let mut sched = rh_ats::scheduler::CapitalScheduler::with_token(
        "USDC",
        Amount::parse("100000000").unwrap(),
    );
    let scenario_id = "sc-dup-test";
    sched.set_scenario_id(scenario_id);

    let sc_rec = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: scenario_id.into(),
        run_id: run_id.into(),
        base_token_address: "USDC".into(),
        initial_capital_raw: "100000000".into(),
        lock_model: "FULL_CYCLE".into(),
        turnover_total: None,
        turnover_per_day: None,
        capital_utilization_amount_time: None,
        time_idle_no_position_ms: None,
        scheduled_count: 0,
        completed_count: 0,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".into(),
        completed_input_raw: "0".into(),
        conflict_count: 0,
        observed_ms: 0,
        status: "INCOMPLETE".into(),
    };
    store.save_capital_scenario(&sc_rec).await.unwrap();

    store
        .save_episode(
            "ep-dup",
            run_id,
            "route",
            "USDC",
            "0",
            "UNSUPPORTED",
            None,
            None,
        )
        .await
        .unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC", 1000, 1010)
        .await
        .unwrap();

    let q_id = "run-sched-dup:route:100:100";
    store
        .save_quote_sample(
            q_id,
            None,
            run_id,
            "route",
            100,
            "100000000",
            "100050000",
            Some(50000),
            Some("50000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1010,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    let amt = Amount::parse("100000000").unwrap();
    let pools = vec!["0xpool1".to_string()];

    // First evaluation: SELECTED
    let d1 = sched.evaluate_candidate(
        run_id,
        q_id,
        "ep-dup",
        100,
        &amt,
        true,
        Some(50000),
        1010,
        1010,
        1000,
        &pools,
    );
    assert_eq!(d1.decision, "SELECTED");
    assert_eq!(sched.decisions().len(), 1);

    // Second evaluation of same quote_sample_id: returns DUPLICATE_QUOTE,
    // but DOES NOT add a duplicate entry to sched.decisions()!
    let d2 = sched.evaluate_candidate(
        run_id,
        q_id,
        "ep-dup",
        100,
        &amt,
        true,
        Some(50000),
        1010,
        1010,
        1000,
        &pools,
    );
    assert_eq!(d2.decision, "REJECTED");
    assert_eq!(d2.reason, "DUPLICATE_QUOTE");
    assert_eq!(
        sched.decisions().len(),
        1,
        "Decisions ledger must remain unique per quote"
    );

    // Save event for the SELECTED decision
    store
        .save_capital_event_v6(
            d1.event_id.as_ref().unwrap(),
            run_id,
            "ep-dup",
            "100000000",
            1010,
            2010,
            "USDC",
            scenario_id,
            q_id,
            Some(1010),
        )
        .await
        .unwrap();

    // Persist all decisions from sched.decisions(): succeeds with 0 conflicts
    for dec in sched.decisions() {
        store.save_capital_decision(dec).await.unwrap();
    }
}

#[tokio::test]
async fn test_knowledge_not_ready_rejection_persistence() {
    let temp_db = tempfile::NamedTempFile::new().unwrap();
    let store = Store::open(temp_db.path().to_str().unwrap(), false)
        .await
        .unwrap();
    let run_id = "run-knr-test";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let sc_rec = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: "sc-knr".into(),
        run_id: run_id.into(),
        base_token_address: "USDC".into(),
        initial_capital_raw: "100000000".into(),
        lock_model: "FULL_CYCLE".into(),
        turnover_total: None,
        turnover_per_day: None,
        capital_utilization_amount_time: None,
        time_idle_no_position_ms: None,
        scheduled_count: 0,
        completed_count: 0,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".into(),
        completed_input_raw: "0".into(),
        conflict_count: 0,
        observed_ms: 0,
        status: "INCOMPLETE".into(),
    };
    store.save_capital_scenario(&sc_rec).await.unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: h(100),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC", 1000, 1010)
        .await
        .unwrap();

    let q_id = "run-knr-test:route:100:100";
    store
        .save_quote_sample(
            q_id,
            None,
            run_id,
            "route",
            100,
            "100000000",
            "100050000",
            Some(50000),
            Some("50000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1010, // knowledge_ready_at_ms = 1010
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    // 1. REJECTED with KNOWLEDGE_NOT_READY before knowledge_ready_at_ms -> ALLOWED
    let knr_decision = rh_ats::scheduler::CapitalDecisionRecord {
        decision_id: "dec-knr-ok".into(),
        run_id: run_id.into(),
        scenario_id: "sc-knr".into(),
        quote_sample_id: q_id.into(),
        block_number: 100,
        amount_in_raw: "100000000".into(),
        net_profit_raw: Some("50000".into()),
        knowledge_ready_at_ms: 1010,
        decision_at_ms: 1005, // 1005 < 1010
        decision: "REJECTED".into(),
        reason: "KNOWLEDGE_NOT_READY".into(),
        event_id: None,
        evidence_version: "v6".into(),
        created_at_ms: 1005,
    };
    assert!(store.save_capital_decision(&knr_decision).await.is_ok());

    // 2. REJECTED with NON_POSITIVE_NET_PROFIT before knowledge_ready_at_ms -> FORBIDDEN
    let mut other_rej = knr_decision.clone();
    other_rej.decision_id = "dec-other-early".into();
    other_rej.quote_sample_id = "run-knr-test:route:100:other".into();
    other_rej.reason = "NON_POSITIVE_NET_PROFIT".into();
    let err = store.save_capital_decision(&other_rej).await.unwrap_err();
    assert_eq!(
        err.to_string(),
        "UNSUPPORTED: DECISION_BEFORE_KNOWLEDGE_READY"
    );
}

#[tokio::test]
async fn test_cli_replay_real_pipeline_full_properties() {
    let temp_dir = tempfile::Builder::new()
        .prefix("demo-replay-test")
        .tempdir()
        .unwrap();
    let db_path = temp_dir
        .path()
        .join("ats_demo.sqlite")
        .to_str()
        .unwrap()
        .to_string();

    let demo_path = if std::path::Path::new("../config/demo.toml").exists() {
        "../config/demo.toml"
    } else {
        "config/demo.toml"
    };
    let base_cfg = tokio::fs::read_to_string(demo_path).await.unwrap();
    let cfg_content = base_cfg.replace("data/demo/ats.sqlite", &db_path);
    let cfg_file = tempfile::NamedTempFile::new().unwrap();
    tokio::fs::write(cfg_file.path(), cfg_content)
        .await
        .unwrap();

    let run_id = "replay-canonical-test-01";

    // First replay: fresh execution
    let snapshot1 = rh_ats::replay::run_replay(cfg_file.path(), run_id)
        .await
        .unwrap();
    assert_eq!(snapshot1["status"], "REPLAY_COMPLETE_DEMO_SYNTHETIC");
    assert_eq!(snapshot1["opportunity_windows_count"], 2);
    assert_eq!(snapshot1["quote_samples_count"], 35);
    assert_eq!(snapshot1["episodes_count"], 2); // 2 window representative episodes for the 2 opportunity windows

    let store = Store::open_with_mode(&db_path, false, Some("DEMO_SYNTHETIC"))
        .await
        .unwrap();

    // Verify all 4 scenarios have 35 decision records each (140 total)
    let total_decisions: (i64,) =
        sqlx::query_as("SELECT COUNT(*) FROM capital_decision_ledger WHERE run_id = ?")
            .bind(run_id)
            .fetch_one(store.pool())
            .await
            .unwrap();
    assert_eq!(total_decisions.0, 140);

    // Verify each decision record is traceable to its quote sample
    let untraceable: (i64,) = sqlx::query_as(
        "SELECT COUNT(*) FROM capital_decision_ledger d
         LEFT JOIN opportunity_quote_samples q ON d.quote_sample_id = q.sample_id
         WHERE d.run_id = ? AND q.sample_id IS NULL",
    )
    .bind(run_id)
    .fetch_one(store.pool())
    .await
    .unwrap();
    assert_eq!(
        untraceable.0, 0,
        "All decisions must trace to a valid quote sample"
    );

    // Verify all 4 scenarios produce distinct, non-trivial results
    let scenarios: Vec<(String, String, Option<f64>, i64)> = sqlx::query_as(
        "SELECT scenario_id, status, turnover_total, scheduled_count FROM capital_scenarios WHERE run_id = ? ORDER BY scenario_id"
    )
    .bind(run_id)
    .fetch_all(store.pool())
    .await
    .unwrap();
    assert_eq!(scenarios.len(), 4);
    for sc in &scenarios {
        assert_eq!(sc.1, "VALID", "Final scenario status must be VALID");
    }

    // Verify late reconstruction divergence:
    // At horizon 1000ms, R curve has profit, while C curve is UNKNOWN: STATE_GAP
    let r_1000: (String, Option<String>) = sqlx::query_as(
        "SELECT status, profit_lower_raw FROM curve_points WHERE view = 'R' AND horizon_ms = 1000 LIMIT 1"
    )
    .fetch_one(store.pool())
    .await
    .unwrap();
    assert_eq!(r_1000.0, "OK");
    assert!(r_1000.1.is_some(), "R curve at 1000ms must observe profit");

    let c_1000: (String, Option<String>) = sqlx::query_as(
        "SELECT status, gap_code FROM curve_points WHERE view = 'C' AND horizon_ms = 1000 LIMIT 1",
    )
    .fetch_one(store.pool())
    .await
    .unwrap();
    assert_eq!(c_1000.0, "UNKNOWN");
    assert_eq!(
        c_1000.1.as_deref(),
        Some("FUTURE_KNOWLEDGE"),
        "C curve at 1000ms must be UNKNOWN: FUTURE_KNOWLEDGE"
    );

    // Verify scenario decisions breakdown: each of the 4 scenarios has exactly 35 decisions
    let scenario_counts: Vec<(String, i64)> = sqlx::query_as(
        "SELECT scenario_id, COUNT(*) FROM capital_decision_ledger WHERE run_id = ? GROUP BY scenario_id ORDER BY scenario_id",
    )
    .bind(run_id)
    .fetch_all(store.pool())
    .await
    .unwrap();
    assert_eq!(scenario_counts.len(), 4);
    for (sc_id, cnt) in &scenario_counts {
        assert_eq!(*cnt, 35, "Scenario {} must have 35 decisions", sc_id);
    }

    // Verify observable differences in selected quote/amount across 4 scenarios
    let sc_100_selected: Vec<(String, String)> = sqlx::query_as(
        "SELECT quote_sample_id, amount_in_raw FROM capital_decision_ledger WHERE run_id = ? AND scenario_id LIKE '%:100U:%' AND decision = 'SELECTED' ORDER BY block_number, amount_in_raw",
    )
    .bind(run_id)
    .fetch_all(store.pool())
    .await
    .unwrap();

    let sc_300_selected: Vec<(String, String)> = sqlx::query_as(
        "SELECT quote_sample_id, amount_in_raw FROM capital_decision_ledger WHERE run_id = ? AND scenario_id LIKE '%:300U:%' AND decision = 'SELECTED' ORDER BY block_number, amount_in_raw",
    )
    .bind(run_id)
    .fetch_all(store.pool())
    .await
    .unwrap();

    let sc_500_selected: Vec<(String, String)> = sqlx::query_as(
        "SELECT quote_sample_id, amount_in_raw FROM capital_decision_ledger WHERE run_id = ? AND scenario_id LIKE '%:500U:%' AND decision = 'SELECTED' ORDER BY block_number, amount_in_raw",
    )
    .bind(run_id)
    .fetch_all(store.pool())
    .await
    .unwrap();

    let sc_1000_selected: Vec<(String, String)> = sqlx::query_as(
        "SELECT quote_sample_id, amount_in_raw FROM capital_decision_ledger WHERE run_id = ? AND scenario_id LIKE '%:1000U:%' AND decision = 'SELECTED' ORDER BY block_number, amount_in_raw",
    )
    .bind(run_id)
    .fetch_all(store.pool())
    .await
    .unwrap();

    assert!(!sc_100_selected.is_empty());
    assert!(!sc_300_selected.is_empty());
    assert!(!sc_500_selected.is_empty());
    assert!(!sc_1000_selected.is_empty());

    assert_ne!(sc_100_selected, sc_300_selected);
    assert_ne!(sc_300_selected, sc_500_selected);
    assert_ne!(sc_500_selected, sc_1000_selected);

    // Verify zero orphan events in capital_events
    let orphan_events: (i64,) = sqlx::query_as(
        "SELECT COUNT(*) FROM capital_events ce
         LEFT JOIN capital_decision_ledger cdl
           ON ce.event_id = cdl.event_id
           AND ce.scenario_id = cdl.scenario_id
           AND ce.quote_sample_id = cdl.quote_sample_id
           AND ce.run_id = cdl.run_id
         WHERE cdl.decision_id IS NULL OR cdl.decision != 'SELECTED'",
    )
    .fetch_one(store.pool())
    .await
    .unwrap();
    assert_eq!(orphan_events.0, 0, "No orphan events permitted");

    // Second replay: Repeat execution on the exact same database -> 100% idempotent
    let snapshot2 = rh_ats::replay::run_replay(cfg_file.path(), run_id)
        .await
        .unwrap();
    assert_eq!(snapshot2["status"], "REPLAY_COMPLETE_DEMO_SYNTHETIC");
    assert_eq!(snapshot2["quote_samples_count"], 35);

    // Verify decision count unchanged after repeat replay
    let total_decisions2: (i64,) =
        sqlx::query_as("SELECT COUNT(*) FROM capital_decision_ledger WHERE run_id = ?")
            .bind(run_id)
            .fetch_one(store.pool())
            .await
            .unwrap();
    assert_eq!(total_decisions2.0, 140);
}

#[tokio::test]
async fn test_atomic_event_decision_rollback_and_incomplete_scenario_guard() {
    let temp_dir = tempfile::Builder::new()
        .prefix("atomic-rollback-test")
        .tempdir()
        .unwrap();
    let db_path = temp_dir
        .path()
        .join("ats_rollback.sqlite")
        .to_str()
        .unwrap()
        .to_string();

    let store = Store::open_with_mode(&db_path, false, Some("DEMO_SYNTHETIC"))
        .await
        .unwrap();

    let run_id = "run-rollback-test";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg-hash")
        .await
        .unwrap();

    let token = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48";
    let ep_id = "ep-rollback-test";
    let route_hash = format!("0x{:064x}", 1234);
    store
        .save_episode(
            ep_id,
            run_id,
            &route_hash,
            token,
            "1000000",
            "UNSUPPORTED",
            Some("1000100"),
            Some("DEMO_REPRESENTATIVE_POSITIVE"),
        )
        .await
        .unwrap();

    let sc_id = "sc-rollback-100u";
    let init_sc = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: sc_id.to_string(),
        run_id: run_id.to_string(),
        base_token_address: token.to_string(),
        initial_capital_raw: "100000000".to_string(),
        lock_model: "FIXED_1000MS".to_string(),
        turnover_total: None,
        turnover_per_day: None,
        capital_utilization_amount_time: None,
        time_idle_no_position_ms: None,
        scheduled_count: 0,
        completed_count: 0,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".to_string(),
        completed_input_raw: "0".to_string(),
        conflict_count: 0,
        observed_ms: 0,
        status: "INCOMPLETE".to_string(),
    };
    store.save_capital_scenario(&init_sc).await.unwrap();

    // 1. Verify finish_run rejects COMPLETE when scenario is INCOMPLETE
    let finish_res = store.finish_run(run_id, "COMPLETE", 3000).await;
    assert!(
        finish_res.is_err(),
        "finish_run must reject COMPLETE when scenarios are INCOMPLETE"
    );
    let run_rec = store.get_run(run_id).await.unwrap().unwrap();
    assert_ne!(
        run_rec["status"], "COMPLETE",
        "Run status must remain RUNNING, never COMPLETE with INCOMPLETE scenarios"
    );

    // 2. Insert valid v6 quote sample with verified anchor
    let block_hash = format!("0x{:064x}", 100);
    let anchor = rh_ats::request::Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: block_hash.clone(),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC_REPLAY", 1500, 1500)
        .await
        .unwrap();

    let qs_id = "qs-rollback-test";
    store
        .save_quote_sample(
            qs_id,
            None,
            run_id,
            &route_hash,
            100,
            "1000000",
            "1000100",
            Some(10),
            Some("100"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1500),
            "DEMO_SYNTHETIC",
            1500,
            1500,
            1500,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    // 3. Test atomic transaction rollback:
    // Event is valid, but decision fails a constraint (decision_at_ms < knowledge_ready_at_ms)
    let event_id = "evt-rollback-test";
    let event_rec = rh_ats::store::CapitalEventRecord {
        event_id,
        run_id,
        episode_id: ep_id,
        amount_in_raw: "1000000",
        selected_at_ms: 1600,
        release_at_ms: 2600,
        base_token_address: token,
        scenario_id: sc_id,
        quote_sample_id: qs_id,
        knowledge_ready_at_ms: Some(1500),
    };

    let invalid_decision = rh_ats::scheduler::CapitalDecisionRecord {
        decision_id: "dec-rollback-test".to_string(),
        run_id: run_id.to_string(),
        scenario_id: sc_id.to_string(),
        quote_sample_id: qs_id.to_string(),
        block_number: 100,
        amount_in_raw: "1000000".to_string(),
        net_profit_raw: Some("100".to_string()),
        knowledge_ready_at_ms: 1500,
        decision_at_ms: 1400, // VIOLATION: before knowledge ready!
        decision: "SELECTED".to_string(),
        reason: "SELECTED_POSITIVE_SPREAD".to_string(),
        event_id: Some(event_id.to_string()),
        evidence_version: "v6".to_string(),
        created_at_ms: 1600,
    };

    let res = store
        .save_capital_decision_with_event(&invalid_decision, Some(&event_rec))
        .await;
    assert!(
        res.is_err(),
        "Must fail due to DECISION_BEFORE_KNOWLEDGE_READY"
    );

    // Verify atomic rollback: event MUST NOT exist in capital_events
    let event_count: (i64,) =
        sqlx::query_as("SELECT COUNT(*) FROM capital_events WHERE event_id = ?")
            .bind(event_id)
            .fetch_one(store.pool())
            .await
            .unwrap();
    assert_eq!(
        event_count.0, 0,
        "Event must be rolled back atomically with decision failure - zero orphan events"
    );

    // Decision must not exist
    let decision_count: (i64,) =
        sqlx::query_as("SELECT COUNT(*) FROM capital_decision_ledger WHERE decision_id = ?")
            .bind(&invalid_decision.decision_id)
            .fetch_one(store.pool())
            .await
            .unwrap();
    assert_eq!(decision_count.0, 0, "Decision must not exist");
}
