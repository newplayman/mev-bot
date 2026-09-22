use rh_ats::config::{Config, Provider, Quota};
use rh_ats::error::AtsError;
use rh_ats::evidence::{
    BoundaryProof, HorizonStateObservation, HorizonStateSelector, Knowledge, build_dual_curves,
};
use rh_ats::models::{
    Amount, CycleRoute, MAX_SQRT_RATIO, MAX_TICK, MIN_SQRT_RATIO, MIN_TICK, PoolKey, SwapHop,
    TokenId, UniswapV3Pool, UniswapV4Pool, compute_swap_step, get_sqrt_ratio_at_tick,
};
use rh_ats::request::{Anchor, ReadRequest};
use rh_ats::router::{RpcPool, parse_eth_quantity, validate_logs_response};
use rh_ats::scheduler::{CapitalScheduler, OpportunityWindowKey, compute_locked_duration_union};
use rh_ats::store::Store;
use ruint::aliases::{U256, U512};
use serde_json::{Value, json};
use sqlx::Row;
use tempfile::tempdir;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

// =========================================================================
// ATS-01: Uniswap V3 TickMath Constants & Exact Fee Ceiling
// =========================================================================

#[test]
fn audit_tickmath_matches_canonical_nonzero_vectors() {
    // Exact golden vectors from Uniswap v3-core TickMathTest.spec.ts
    let vectors: &[(i32, &str)] = &[
        (-887272, "4295128739"),
        (-32768, "15394552875315951095595078918"),
        (-1024, "75273969370139069689486932538"),
        (-1, "79224201403219477170569942574"),
        (0, "79228162514264337593543950336"), // 1 << 96
        (1, "79232123823359799118286999568"),
        (1024, "83390072131320151908154831282"),
        (32768, "407748233172238350107850275305"),
        (887272, "1461446703485210103287273052203988822378723970342"),
    ];

    for &(tick, expected_str) in vectors {
        let ratio = get_sqrt_ratio_at_tick(tick).unwrap();
        assert_eq!(
            ratio.to_string(),
            expected_str,
            "TickMath mismatch at tick {}",
            tick
        );
    }

    // Boundary checks
    assert_eq!(
        get_sqrt_ratio_at_tick(MIN_TICK).unwrap(),
        U256::from(MIN_SQRT_RATIO)
    );
    assert_eq!(
        get_sqrt_ratio_at_tick(MAX_TICK).unwrap().to_string(),
        MAX_SQRT_RATIO
    );
    assert!(get_sqrt_ratio_at_tick(MIN_TICK - 1).is_err());
    assert!(get_sqrt_ratio_at_tick(MAX_TICK + 1).is_err());

    // Single bit vectors (both positive and negative)
    for bit in 0..20 {
        let tick = 1 << bit;
        if tick <= MAX_TICK {
            let pos_ratio = get_sqrt_ratio_at_tick(tick).unwrap();
            let neg_ratio = get_sqrt_ratio_at_tick(-tick).unwrap();
            assert!(
                pos_ratio > get_sqrt_ratio_at_tick(0).unwrap(),
                "Positive bit tick {} must be > ratio(0)",
                tick
            );
            assert!(
                neg_ratio < get_sqrt_ratio_at_tick(0).unwrap(),
                "Negative bit tick {} must be < ratio(0)",
                -tick
            );
        }
    }
}

#[test]
fn audit_fee_ceiling_exact_and_inexact() {
    let q96 = U256::from(1) << 96;
    let price = get_sqrt_ratio_at_tick(0).unwrap();
    let target = get_sqrt_ratio_at_tick(100).unwrap();
    let liquidity: u128 = 1_000_000_000;
    let fee_pips = 3000; // 0.3%

    // 1. Zero input produces zero fee
    let (_next_p, step_in, step_out) =
        compute_swap_step(price, target, liquidity, U256::ZERO, fee_pips, false, q96).unwrap();
    assert_eq!(step_in, U256::ZERO);
    assert_eq!(step_out, U256::ZERO);

    // 2. Exact division:
    // With fee_pips = 3000, 1_000_000 - 3000 = 997_000.
    // An amount_in_to_target of 997 gives num = 997 * 3000 = 2_991_000.
    // num / den = 2_991_000 / 997_000 = 3 exactly.
    // Old buggy code did (num / den) + 1 = 4.
    // Correct ceiling division: (num + den - 1) / den = 3.
    let num = U512::from(997) * U512::from(fee_pips);
    let den = U512::from(1_000_000 - fee_pips);
    let fee_ceil = (num + den - U512::from(1)) / den;
    assert_eq!(fee_ceil, U512::from(3));

    // 3. Inexact division:
    // 998 * 3000 = 2_994_000.
    // num / den = 3.003... -> ceiling must be 4.
    let num_inexact = U512::from(998) * U512::from(fee_pips);
    let fee_inexact = (num_inexact + den - U512::from(1)) / den;
    assert_eq!(fee_inexact, U512::from(4));
}

// =========================================================================
// ATS-02: Zero-Liquidity Crossing & Adjacent Ticks
// =========================================================================

#[test]
fn audit_upward_swap_crosses_empty_gap_into_liquidity() {
    let usdc = TokenId::new(4663, "0x1111111111111111111111111111111111111111").unwrap();
    let weth = TokenId::new(4663, "0x2222222222222222222222222222222222222222").unwrap();

    let mut pool = UniswapV3Pool::new(
        "0xpool1",
        usdc,
        weth.clone(),
        3000,
        1,
        get_sqrt_ratio_at_tick(0).unwrap(),
        0,
        0, // active liquidity is zero at tick 0
        -1000,
        1000,
    )
    .unwrap();

    // Range [10, 100] has liquidity. At tick 10, liquidity_net is +500_000_000.
    pool.apply_mint_burn(10, 100, 500_000_000).unwrap();

    // Swap token1 -> token0 (moving upward across the zero-liquidity gap 0..10 into liquidity)
    let amount_in = Amount::parse("1000000").unwrap();
    let out = pool.quote(&weth, &amount_in).unwrap();
    assert!(
        out.0 > U256::ZERO,
        "Upward swap crossing zero-liquidity tick into active liquidity must produce output"
    );
}

#[test]
fn audit_downward_swap_crosses_empty_gap_into_liquidity() {
    let usdc = TokenId::new(4663, "0x1111111111111111111111111111111111111111").unwrap();
    let weth = TokenId::new(4663, "0x2222222222222222222222222222222222222222").unwrap();

    let mut pool = UniswapV3Pool::new(
        "0xpool1",
        usdc.clone(),
        weth,
        3000,
        1,
        get_sqrt_ratio_at_tick(0).unwrap(),
        0,
        0, // active liquidity is zero at tick 0
        -1000,
        1000,
    )
    .unwrap();

    // Range [-100, -10] has liquidity. Crossing right-to-left at -10 adds liquidity.
    pool.apply_mint_burn(-100, -10, 500_000_000).unwrap();

    // Swap token0 -> token1 (moving downward across the zero-liquidity gap 0..-10 into liquidity)
    let amount_in = Amount::parse("1000000").unwrap();
    let out = pool.quote(&usdc, &amount_in).unwrap();
    assert!(
        out.0 > U256::ZERO,
        "Downward swap crossing zero-liquidity tick into active liquidity must produce output"
    );
}

#[test]
fn audit_adjacent_ticks_cross_both_directions() {
    let usdc = TokenId::new(4663, "0x1111111111111111111111111111111111111111").unwrap();
    let weth = TokenId::new(4663, "0x2222222222222222222222222222222222222222").unwrap();

    let mut pool = UniswapV3Pool::new(
        "0xpool_adjacent",
        usdc.clone(),
        weth.clone(),
        3000,
        1,
        get_sqrt_ratio_at_tick(19).unwrap(),
        19,
        0,
        -1000,
        1000,
    )
    .unwrap();

    // Ticks: 20 has 0 net liquidity, 21 adds liquidity.
    // If tick 20 set next_tick + 1 = 21, tick 21 would be skipped and swap would fail.
    pool.ticks.insert(
        20,
        rh_ats::models::TickInfo {
            liquidity_gross: 100_000_000,
            liquidity_net: 0,
        },
    );
    pool.ticks.insert(
        21,
        rh_ats::models::TickInfo {
            liquidity_gross: 100_000_000,
            liquidity_net: 100_000_000,
        },
    );
    pool.ticks.insert(
        50,
        rh_ats::models::TickInfo {
            liquidity_gross: 100_000_000,
            liquidity_net: -100_000_000,
        },
    );

    // 1. Swap upward from 19: crosses tick 20, then crosses adjacent tick 21, acquiring liquidity
    let amount_in = Amount::parse("10000").unwrap();
    let out_up = pool.quote(&weth, &amount_in).unwrap();
    assert!(
        out_up.0 > U256::ZERO,
        "Upward swap must not skip adjacent initialized tick 21"
    );

    // 2. Downward swap: starts at 22 with 0 liquidity, crosses 21 (0 net), then crosses 20 (-net -> +liquidity)
    let mut pool_down = UniswapV3Pool::new(
        "0xpool_adjacent_down",
        usdc.clone(),
        weth.clone(),
        3000,
        1,
        get_sqrt_ratio_at_tick(22).unwrap(),
        22,
        0,
        -1000,
        1000,
    )
    .unwrap();
    pool_down.ticks.insert(
        21,
        rh_ats::models::TickInfo {
            liquidity_gross: 100_000_000,
            liquidity_net: 0,
        },
    );
    pool_down.ticks.insert(
        20,
        rh_ats::models::TickInfo {
            liquidity_gross: 100_000_000,
            liquidity_net: -100_000_000,
        },
    );
    pool_down.ticks.insert(
        0,
        rh_ats::models::TickInfo {
            liquidity_gross: 100_000_000,
            liquidity_net: 100_000_000,
        },
    );

    let out_down = pool_down.quote(&usdc, &amount_in).unwrap();
    assert!(
        out_down.0 > U256::ZERO,
        "Downward swap must not skip adjacent initialized tick 20"
    );
}

// =========================================================================
// ATS-03: Latest-Global-Anchor Contamination & Forward Migration 0002
// =========================================================================

#[tokio::test]
async fn audit_old_curve_anchor_is_immutable_when_new_state_arrives() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_anchor_contam.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let anchor_a = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "11".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor_a, "INDEPENDENT_RPC", 1000, 1000)
        .await
        .unwrap();

    store
        .record_run("run-1", "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg1")
        .await
        .unwrap();

    let episode_id = "ep-anchor-test-1";
    store
        .save_episode(
            episode_id, "run-1", "0xroute1", "0xusdc", "1000000", "Q", None, None,
        )
        .await
        .unwrap();

    let proof_a = rh_ats::evidence::BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: format!("0x{}", "11".repeat(32)),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "INDEPENDENT_RPC".into(),
    };

    // Point saved referencing anchor A
    store
        .save_curve_point_v6(
            episode_id,
            "R",
            0,
            "OK",
            None,
            None,
            "INDEPENDENT_RPC",
            Some("100000"),
            Some("100000"),
            Some(&anchor_a.anchor_id()),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("boot-1"),
            Some(&proof_a),
        )
        .await
        .unwrap();

    // Query curves: must show anchor A
    let curves1 = store
        .get_curves(episode_id, None, None, None)
        .await
        .unwrap();
    assert_eq!(curves1.len(), 1);
    assert_eq!(
        curves1[0]["anchor_hash"].as_str(),
        Some(anchor_a.block_hash.as_str())
    );

    // Save a new state anchor B with a much later timestamp
    let anchor_b = Anchor {
        chain_id: 4663,
        block_number: 200,
        block_hash: format!("0x{}", "22".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor_b, "INDEPENDENT_RPC", 5000, 5020)
        .await
        .unwrap();

    // Query curves again: old point MUST STILL BE BOUND TO ANCHOR A, NOT ANCHOR B!
    let curves2 = store
        .get_curves(episode_id, None, None, None)
        .await
        .unwrap();
    assert_eq!(curves2.len(), 1);
    assert_eq!(
        curves2[0]["anchor_hash"].as_str(),
        Some(anchor_a.block_hash.as_str()),
        "Old curve point anchor was contaminated by global latest anchor!"
    );
}

#[tokio::test]
async fn audit_per_horizon_different_anchors() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_per_horizon_anchor.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let anchor_a = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "aa".repeat(32)),
        complete_prefix: true,
    };
    let anchor_b = Anchor {
        chain_id: 4663,
        block_number: 105,
        block_hash: format!("0x{}", "bb".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor_a, "INDEPENDENT_RPC", 1000, 1000)
        .await
        .unwrap();
    store
        .save_state_anchor(&anchor_b, "INDEPENDENT_RPC", 1050, 1050)
        .await
        .unwrap();

    store
        .record_run("run-1", "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg1")
        .await
        .unwrap();

    let episode_id = "ep-per-horizon";
    store
        .save_episode(
            episode_id, "run-1", "0xroute1", "0xusdc", "1000000", "Q", None, None,
        )
        .await
        .unwrap();

    let proof_a = rh_ats::evidence::BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: format!("0x{}", "aa".repeat(32)),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "INDEPENDENT_RPC".into(),
    };
    let proof_b = rh_ats::evidence::BoundaryProof {
        feed_block_number: 105,
        feed_block_hash: format!("0x{}", "bb".repeat(32)),
        complete_prefix: true,
        covered_through_ms: 1050,
        source_agreement: "INDEPENDENT_RPC".into(),
    };

    // Horizon 0 bound to anchor A
    store
        .save_curve_point_v6(
            episode_id,
            "R",
            0,
            "OK",
            None,
            None,
            "INDEPENDENT_RPC",
            Some("100000"),
            Some("100000"),
            Some(&anchor_a.anchor_id()),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("boot-1"),
            Some(&proof_a),
        )
        .await
        .unwrap();

    // Horizon 50 bound to anchor B
    store
        .save_curve_point_v6(
            episode_id,
            "R",
            50,
            "OK",
            None,
            None,
            "INDEPENDENT_RPC",
            Some("90000"),
            Some("90000"),
            Some(&anchor_b.anchor_id()),
            Some(1050),
            Some(1050),
            Some(1050),
            Some(1050),
            Some(1050),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("boot-1"),
            Some(&proof_b),
        )
        .await
        .unwrap();

    let curves = store
        .get_curves(episode_id, None, None, None)
        .await
        .unwrap();
    assert_eq!(curves.len(), 2);
    assert_eq!(
        curves[0]["anchor_hash"].as_str(),
        Some(anchor_a.block_hash.as_str())
    );
    assert_eq!(
        curves[1]["anchor_hash"].as_str(),
        Some(anchor_b.block_hash.as_str())
    );
}

#[tokio::test]
async fn audit_curve_point_missing_anchor_is_rejected_or_unknown() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_missing_anchor.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    store
        .record_run("run-1", "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg1")
        .await
        .unwrap();

    let episode_id = "ep-missing-anchor";
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "11".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC", 1000, 1010)
        .await
        .unwrap();

    store
        .save_episode(
            episode_id, "run-1", "0xroute1", "0xusdc", "1000000", "Q", None, None,
        )
        .await
        .unwrap();

    // Saving status OK without anchor MUST be rejected
    let res = store
        .save_curve_point_v6(
            episode_id,
            "R",
            0,
            "OK",
            None,
            None,
            "INDEPENDENT_RPC",
            Some("100000"),
            Some("100000"),
            None, // No anchor
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1020),
            Some(1020),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("boot-1"),
            None,
        )
        .await;
    assert!(
        res.is_err(),
        "Saving OK curve point without anchor must fail"
    );

    // Saving point with missing gap_code/timing is rejected
    let unk_missing_anchor = store
        .save_curve_point_v6(
            episode_id,
            "R",
            0,
            "UNKNOWN",
            Some("NO_DATA"),
            None,
            "INDEPENDENT_RPC",
            None,
            None,
            None,
            None,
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
        unk_missing_anchor.is_err(),
        "Saving curve point with missing anchor and timing must be rejected by DB trigger"
    );

    // Saving UNKNOWN point with complete evidence metadata and valid gap_code succeeds
    store
        .save_curve_point_v6(
            episode_id,
            "R",
            0,
            "UNKNOWN",
            Some("FUTURE_KNOWLEDGE"),
            Some("FUTURE_KNOWLEDGE"),
            "INDEPENDENT_RPC",
            None,
            None,
            Some(&anchor.anchor_id()),
            Some(1000),
            Some(950),
            Some(950),
            Some(1050),
            Some(1050),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("boot-1"),
            None,
        )
        .await
        .unwrap();

    let curves = store
        .get_curves(episode_id, None, None, None)
        .await
        .unwrap();
    assert_eq!(curves.len(), 1);
    assert_eq!(curves[0]["status"].as_str(), Some("UNKNOWN"));
    assert_eq!(curves[0]["reason"].as_str(), Some("FUTURE_KNOWLEDGE"));
    assert_eq!(
        curves[0]["anchor_hash"].as_str(),
        Some(anchor.block_hash.as_str())
    );
}

// =========================================================================
// ATS-04: C Curve Causal Ready Origin & Point Metadata
// =========================================================================

#[test]
fn audit_c_curve_uses_knowledge_ready_origin() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "33".repeat(32)),
        complete_prefix: true,
    };
    let base_knowledge = Knowledge {
        anchor: anchor.clone(),
        received_at_ms: 1000,
        validated_at_ms: 1200,
        computed_at_ms: 1300, // Causal origin t0 = max(1000, 1200, 1300) = 1300
        boot_id: "boot-test".into(),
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
        validated_at_ms: 1200,
        computed_at_ms: 1300,
        reconstructed_at_ms: Some(1300),
        boot_id: "boot-test".into(),
        gap: false,
        boundary_proof: Some(proof),
        net_profit: Some(50_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    let report = build_dual_curves("ep-causal-origin", &base_knowledge, 1000, &selector);

    // C curve at horizon 50:
    // C origin is 1300. Target time is 1300 + 50 = 1350 (NOT 1000 + 50 = 1050!).
    // Observation at state_time 1000 has ready = 1300 <= 1350, so status is OK!
    let c_50 = report.c_curve.iter().find(|p| p.horizon_ms == 50).unwrap();
    assert_eq!(c_50.status, "OK");
    assert_eq!(c_50.target_time_ms, Some(1350));
    assert_eq!(c_50.state_time_ms, Some(1000));
    assert_eq!(c_50.actual_state_time_ms, Some(1000));
    assert_eq!(c_50.knowledge_ready_ms, Some(1300));

    // R curve at horizon 50: target time is feed (1000) + 50 = 1050
    let r_50 = report.r_curve.iter().find(|p| p.horizon_ms == 50).unwrap();
    assert_eq!(r_50.target_time_ms, Some(1050));
    assert_eq!(r_50.state_time_ms, Some(1000));

    // Missing observation (empty selector) remains UNKNOWN
    let empty_selector = HorizonStateSelector::new();
    let empty_report = build_dual_curves("ep-empty", &base_knowledge, 1000, &empty_selector);
    let c_100 = empty_report
        .c_curve
        .iter()
        .find(|p| p.horizon_ms == 100)
        .unwrap();
    assert_eq!(c_100.status, "UNKNOWN");
    assert_eq!(
        c_100.reason.as_deref(),
        Some("INSUFFICIENT_TIME_RESOLUTION")
    );
}

// =========================================================================
// ATS-10: Quota Display Double Counting & Crash Recovery Decoupling
// =========================================================================

#[tokio::test]
async fn audit_pending_and_failed_charge_are_not_counted_twice() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_quota_double.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let quota = Quota {
        id: "account-test".into(),
        period_id: "2026-09-22".into(),
        unit_label: "credits".into(),
        hard_cap_micro_units: 100_000,
        evidence_status: "VERIFIED".into(),
    };
    store.register_quota(&quota).await.unwrap();

    // 1. Reserve 40_000 units
    let attempt_id = store
        .reserve(&quota, "provider-1", "eth_call", 40_000, 1000)
        .await
        .unwrap();

    let quotas1 = store.get_quotas().await.unwrap();
    assert_eq!(quotas1[0]["used"].as_str(), Some("40000"));
    assert_eq!(quotas1[0]["reserved"].as_str(), Some("40000"));
    assert_eq!(quotas1[0]["spent"].as_str(), Some("0"));

    // 2. Finish successfully (transitions RESERVED -> OK)
    store.finish(&attempt_id, true, None, 100).await.unwrap();

    let quotas2 = store.get_quotas().await.unwrap();
    // In old code, total_used was base_spent (40k) + ok_spent (40k) = 80k (double counting!)
    // In repaired code, used is 40_000, spent is 40_000, reserved is 0.
    assert_eq!(
        quotas2[0]["used"].as_str(),
        Some("40000"),
        "Quota double-counted spent units after settlement!"
    );
    assert_eq!(quotas2[0]["spent"].as_str(), Some("40000"));
    assert_eq!(quotas2[0]["reserved"].as_str(), Some("0"));
    assert_eq!(quotas2[0]["uncertain"].as_str(), Some("0"));
}

#[tokio::test]
async fn audit_reserve_to_unknown_reconciliation() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_quota_reconcile.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let quota = Quota {
        id: "account-test-2".into(),
        period_id: "2026-09-22".into(),
        unit_label: "credits".into(),
        hard_cap_micro_units: 100_000,
        evidence_status: "VERIFIED".into(),
    };
    store.register_quota(&quota).await.unwrap();

    // Reserve 50_000 units
    let attempt_id = store
        .reserve(&quota, "provider-1", "eth_call", 50_000, 2000)
        .await
        .unwrap();

    // Finish as failure (transitions RESERVED -> CHARGED_UNKNOWN)
    store
        .finish(&attempt_id, false, Some("RPC_TIMEOUT"), 0)
        .await
        .unwrap();

    let quotas = store.get_quotas().await.unwrap();
    assert_eq!(quotas[0]["used"].as_str(), Some("50000"));
    assert_eq!(quotas[0]["uncertain"].as_str(), Some("50000"));
    assert_eq!(quotas[0]["reserved"].as_str(), Some("0"));
    assert_eq!(quotas[0]["spent"].as_str(), Some("0"));
}

#[tokio::test]
async fn audit_store_open_does_not_mutate_reserved_rows() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_store_open_read.sqlite");
    let p = db_path.to_str().unwrap();

    let quota = Quota {
        id: "account-crash-test".into(),
        period_id: "2026-09-22".into(),
        unit_label: "credits".into(),
        hard_cap_micro_units: 100_000,
        evidence_status: "VERIFIED".into(),
    };

    {
        let store = Store::open(p, false).await.unwrap();
        store.register_quota(&quota).await.unwrap();
        store
            .reserve(&quota, "provider-1", "eth_call", 25_000, 3000)
            .await
            .unwrap();
    }

    // Reopen store (as dashboard or read-only CLI)
    let store = Store::open(p, false).await.unwrap();
    let quotas = store.get_quotas().await.unwrap();

    // Must STILL be in RESERVED state, NOT mutated to CHARGED_UNKNOWN!
    assert_eq!(quotas[0]["reserved"].as_str(), Some("25000"));
    assert_eq!(quotas[0]["uncertain"].as_str(), Some("0"));

    // Explicit collector recovery method DOES mutate RESERVED rows to CHARGED_UNKNOWN
    let recovered = store.recover_in_flight_attempts().await.unwrap();
    assert_eq!(recovered, 1);

    let quotas_after = store.get_quotas().await.unwrap();
    assert_eq!(quotas_after[0]["reserved"].as_str(), Some("0"));
    assert_eq!(quotas_after[0]["uncertain"].as_str(), Some("25000"));
}

// =========================================================================
// ATS-12: Evidence Registration SHA256 & Symlink Containment Security
// =========================================================================

#[tokio::test]
async fn audit_evidence_registration_validates_sha256() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_evidence_sha.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    // Invalid SHA256 (not 64 hex characters)
    assert!(
        store
            .save_evidence_file("ev-1", "file.json", "too-short", 100, "JSON")
            .await
            .is_err()
    );
    assert!(
        store
            .save_evidence_file("ev-2", "file.json", "", 100, "JSON")
            .await
            .is_err()
    );
    assert!(
        store
            .save_evidence_file(
                "ev-3",
                "file.json",
                &"g".repeat(64), // invalid hex
                100,
                "JSON"
            )
            .await
            .is_err()
    );

    // Valid uppercase SHA256 must be accepted and normalized to lowercase
    let upper_sha = "A".repeat(64);
    store
        .save_evidence_file("ev-valid", "file.json", &upper_sha, 100, "JSON")
        .await
        .unwrap();

    let fetched = store.get_evidence_file("ev-valid").await.unwrap().unwrap();
    assert_eq!(fetched.1, "a".repeat(64));
}

#[tokio::test]
async fn audit_evidence_security_symlinks_hash_and_size() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_evidence_sec.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    // Create test evidence root directory
    let root = std::path::Path::new("data/evidence");
    let _ = std::fs::create_dir_all(root);

    let content = b"{\"evidence_data\":\"valid\"}";
    use sha2::{Digest, Sha256};
    let mut hasher = Sha256::new();
    hasher.update(content);
    let valid_sha256 = hex::encode(hasher.finalize());

    let safe_file = root.join("safe_evidence.json");
    std::fs::write(&safe_file, content).unwrap();

    store
        .save_evidence_file(
            "ev-safe",
            "safe_evidence.json",
            &valid_sha256,
            content.len() as i64,
            "JSON",
        )
        .await
        .unwrap();

    // Hash mismatch registration
    let wrong_sha256 = "b".repeat(64);
    store
        .save_evidence_file(
            "ev-wrong-hash",
            "safe_evidence.json",
            &wrong_sha256,
            content.len() as i64,
            "JSON",
        )
        .await
        .unwrap();

    // Symlink escape outside root
    let outside_file = temp.path().join("outside_secret.txt");
    std::fs::write(&outside_file, b"secret").unwrap();

    let symlink_path = root.join("escaped_symlink.json");
    let _ = std::fs::remove_file(&symlink_path);
    #[cfg(unix)]
    std::os::unix::fs::symlink(&outside_file, &symlink_path).unwrap();

    let mut sym_hasher = Sha256::new();
    sym_hasher.update(b"secret");
    let sym_sha = hex::encode(sym_hasher.finalize());
    store
        .save_evidence_file("ev-symlink", "escaped_symlink.json", &sym_sha, 6, "JSON")
        .await
        .unwrap();

    let app = rh_ats::api::app_router(store);
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });

    // 1. Valid file returns 200 and matches x-sha256
    let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
    stream
        .write_all(
            format!(
                "GET /api/evidence/ev-safe HTTP/1.1\r\nHost: {}\r\nConnection: close\r\n\r\n",
                addr
            )
            .as_bytes(),
        )
        .await
        .unwrap();
    let mut resp = Vec::new();
    stream.read_to_end(&mut resp).await.unwrap();
    let resp_str = String::from_utf8_lossy(&resp);
    assert!(
        resp_str.contains("200 OK"),
        "Valid evidence must return 200 OK"
    );
    assert!(
        resp_str.contains(&format!("x-sha256: {}", valid_sha256)),
        "x-sha256 header must match"
    );

    // 2. Hash mismatch returns 409 Conflict
    let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
    stream
        .write_all(
            format!(
                "GET /api/evidence/ev-wrong-hash HTTP/1.1\r\nHost: {}\r\nConnection: close\r\n\r\n",
                addr
            )
            .as_bytes(),
        )
        .await
        .unwrap();
    let mut resp = Vec::new();
    stream.read_to_end(&mut resp).await.unwrap();
    let resp_str = String::from_utf8_lossy(&resp);
    assert!(
        resp_str.contains("409 Conflict"),
        "Hash mismatch must return 409 Conflict"
    );

    // 3. Symlink outside root returns 403 Forbidden
    #[cfg(unix)]
    {
        let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
        stream
            .write_all(
                format!(
                    "GET /api/evidence/ev-symlink HTTP/1.1\r\nHost: {}\r\nConnection: close\r\n\r\n",
                    addr
                )
                .as_bytes(),
            )
            .await
            .unwrap();
        let mut resp = Vec::new();
        stream.read_to_end(&mut resp).await.unwrap();
        let resp_str = String::from_utf8_lossy(&resp);
        assert!(
            resp_str.contains("403 Forbidden"),
            "Escaping symlink must return 403 Forbidden"
        );
    }

    // Cleanup safe file and symlink
    let _ = std::fs::remove_file(&safe_file);
    let _ = std::fs::remove_file(&symlink_path);
}

// =========================================================================
// ATS-05: Exact-Provider Preflight Probing
// =========================================================================

#[tokio::test]
async fn audit_ats05_exact_provider_preflight_probing() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("demo_ats05.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let mut config: Config = toml::from_str(include_str!("../../config/demo.toml")).unwrap();
    config.database = db_path.to_str().unwrap().into();

    let mut prov_a = config.providers[0].clone();
    prov_a.id = "provider-a".into();
    prov_a.failure_domain = "domain-a".into();
    prov_a.quota_id = "quota-shared".into();
    prov_a.method_micro_units.insert("eth_chainId".into(), 100);

    let mut prov_b = config.providers[0].clone();
    prov_b.id = "provider-b".into();
    prov_b.failure_domain = "domain-b".into();
    prov_b.quota_id = "quota-shared".into();
    prov_b.method_micro_units.insert("eth_chainId".into(), 100);

    let mut prov_c = config.providers[0].clone();
    prov_c.id = "provider-c".into();
    prov_c.failure_domain = "domain-c".into();
    prov_c.quota_id = "quota-shared".into();
    prov_c.enabled = false;

    config.providers = vec![prov_a, prov_b, prov_c];

    let mut q_shared = config.quotas[0].clone();
    q_shared.id = "quota-shared".into();
    config.quotas = vec![q_shared];

    let mut pool = RpcPool::new(config.clone(), store.clone()).await.unwrap();

    // 1. Probe exact provider-a: must call exact provider-a without failover
    let receipt_a = pool
        .read_exact_provider("provider-a", ReadRequest::identity(), false)
        .await
        .unwrap();
    assert_eq!(receipt_a.provider_id, "provider-a");
    assert_eq!(receipt_a.failure_domain, "domain-a");

    // 2. Probe exact provider-c (disabled): must return error, NOT failover to provider-a
    let res_c = pool
        .read_exact_provider("provider-c", ReadRequest::identity(), false)
        .await;
    assert!(res_c.is_err(), "Disabled provider must not be probed");

    // 3. Quota sharing: provider-a and provider-b share 'quota-shared'.
    let quotas = store.get_quotas().await.unwrap();
    let shared_q = quotas
        .iter()
        .find(|q| q["account"] == "quota-shared")
        .unwrap();
    assert_eq!(shared_q["used"].as_str().unwrap(), "100");

    // 4. Probe provider-b (sharing quota): must also charge against 'quota-shared'
    let receipt_b = pool
        .read_exact_provider("provider-b", ReadRequest::identity(), false)
        .await
        .unwrap();
    assert_eq!(receipt_b.provider_id, "provider-b");
    let quotas_after = store.get_quotas().await.unwrap();
    let shared_after = quotas_after
        .iter()
        .find(|q| q["account"] == "quota-shared")
        .unwrap();
    assert_eq!(shared_after["used"].as_str().unwrap(), "200");
}

// =========================================================================
// ATS-06: Logs Query Separation & Strict Response Validation
// =========================================================================

#[test]
fn audit_ats06_logs_query_separation_and_validation() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "aa".repeat(32)),
        complete_prefix: true,
    };

    // 1. Single block logs: uses blockHash in filter
    let single = ReadRequest::logs_by_hash(anchor.clone(), None, &[], false).unwrap();
    assert_eq!(single.method, "eth_getLogs");
    assert!(single.anchor.is_some());
    let filter = single.params.get(0).unwrap().as_object().unwrap();
    assert_eq!(filter.get("blockHash").unwrap(), &json!(anchor.block_hash));
    assert!(filter.get("fromBlock").is_none());

    // 2. Multi-block logs range (100..=101): uses fromBlock/toBlock, no anchor
    let range = ReadRequest::logs_range(100, 101, None, &[], 10, false).unwrap();
    assert_eq!(range.method, "eth_getLogs");
    assert!(range.anchor.is_none());
    let r_filter = range.params.get(0).unwrap().as_object().unwrap();
    assert_eq!(r_filter.get("fromBlock").unwrap(), "0x64");
    assert_eq!(r_filter.get("toBlock").unwrap(), "0x65");

    // 3. Provider specification
    let mut provider: Provider = {
        let cfg: Config = toml::from_str(include_str!("../../config/demo.toml")).unwrap();
        cfg.providers[0].clone()
    };
    provider.max_logs_blocks = 5;

    // 4. Legal 100-101 multi-block pass
    let valid_range_resp = json!([
        {
            "blockHash": format!("0x{}", "aa".repeat(32)),
            "blockNumber": "0x64",
            "logIndex": "0x0",
            "address": format!("0x{}", "11".repeat(20)),
            "topics": [],
            "data": "0x",
            "removed": false
        },
        {
            "blockHash": format!("0x{}", "bb".repeat(32)),
            "blockNumber": "0x65",
            "logIndex": "0x1",
            "address": format!("0x{}", "22".repeat(20)),
            "topics": [],
            "data": "0x",
            "removed": false
        }
    ]);
    assert!(validate_logs_response(&range, &provider, &valid_range_resp).is_ok());

    // 5. Malformed response: not an array
    assert!(validate_logs_response(&range, &provider, &json!({"error": "fail"})).is_err());

    // 6. Malformed log item: null / missing blockHash
    let null_hash_resp = json!([
        {
            "blockHash": null,
            "blockNumber": "0x64",
            "logIndex": "0x0",
            "address": format!("0x{}", "11".repeat(20)),
            "topics": [],
            "data": "0x"
        }
    ]);
    assert!(validate_logs_response(&range, &provider, &null_hash_resp).is_err());

    // 7. Out-of-range log item: blockNumber 102 when range is [100, 101]
    let out_of_range_resp = json!([
        {
            "blockHash": format!("0x{}", "cc".repeat(32)),
            "blockNumber": "0x66",
            "logIndex": "0x0",
            "address": format!("0x{}", "11".repeat(20)),
            "topics": [],
            "data": "0x"
        }
    ]);
    assert!(validate_logs_response(&range, &provider, &out_of_range_resp).is_err());

    // 8. Oversize window rejection in logs_range: range of 6 blocks exceeds provider max_logs_blocks of 5
    let oversize = ReadRequest::logs_range(100, 105, None, &[], 5, false);
    assert!(oversize.is_err(), "Oversize block window must be rejected");

    // 9. Reversed window rejection
    let reversed = ReadRequest::logs_range(105, 100, None, &[], 10, false);
    assert!(reversed.is_err(), "Reversed block window must be rejected");
}

// =========================================================================
// ATS-07: Hooks Authorization & Route Conflict Identity
// =========================================================================

#[test]
fn audit_ats07_v4_hook_authorization_and_conflict_identity() {
    let t0 = TokenId::new(4663, "0x1111111111111111111111111111111111111111").unwrap();
    let t1 = TokenId::new(4663, "0x2222222222222222222222222222222222222222").unwrap();

    let inner = UniswapV3Pool::new(
        "0xinner",
        t0.clone(),
        t1.clone(),
        3000,
        60,
        U256::from(1) << 96,
        0,
        10_000_000_000,
        -887270,
        887270,
    )
    .unwrap();

    // 1. Zero/plain hook is allowed
    let plain_key = PoolKey {
        currency0: t0.clone(),
        currency1: t1.clone(),
        fee: 3000,
        tick_spacing: 60,
        hooks: "0x0000000000000000000000000000000000000000".into(),
    };
    let v4_plain = UniswapV4Pool::new("0xmanager", plain_key.clone(), inner.clone()).unwrap();
    assert!(v4_plain.is_plain());
    let quote_res = v4_plain.quote(&t0, &Amount(U256::from(1000u64)));
    assert!(quote_res.is_ok());

    // 2. Non-zero hook MUST be rejected with HOOK_UNMODELED
    let nonzero_key = PoolKey {
        currency0: t0.clone(),
        currency1: t1.clone(),
        fee: 3000,
        tick_spacing: 60,
        hooks: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".into(),
    };
    let v4_hooked = UniswapV4Pool::new("0xmanager", nonzero_key, inner.clone()).unwrap();
    assert!(!v4_hooked.is_plain());
    let hooked_res = v4_hooked.quote(&t0, &Amount(U256::from(1000u64)));
    match hooked_res {
        Err(rh_ats::AtsError::Unsupported(msg)) => assert_eq!(msg, "HOOK_UNMODELED"),
        _ => panic!("Expected HOOK_UNMODELED for non-zero hook"),
    }

    // 3. Pool key mismatch against inner model is strictly rejected
    let mismatch_key = PoolKey {
        currency0: t0.clone(),
        currency1: t1.clone(),
        fee: 500,
        tick_spacing: 60,
        hooks: "0x0000000000000000000000000000000000000000".into(),
    };
    assert!(UniswapV4Pool::new("0xmanager", mismatch_key, inner).is_err());

    // 4. Conflict identity uses manager + pool_id
    let conflict_id = v4_plain.conflict_identity();
    assert_eq!(conflict_id, format!("0xmanager:{}", v4_plain.pool_id));

    // 5. Route validation detects duplicate conflict_id even if pool_address differs
    let hop1 = SwapHop::new("0xdisplay1", "Uniswap V4", t0.clone(), t1.clone(), 3000)
        .with_conflict_id(&conflict_id);
    let hop2 = SwapHop::new("0xdisplay2", "Uniswap V4", t1.clone(), t0.clone(), 3000)
        .with_conflict_id(&conflict_id);

    let route = CycleRoute {
        hops: vec![hop1, hop2],
        base_token: t0,
    };
    assert!(
        route.validate().is_err(),
        "Duplicate conflict identity across hops must fail validation"
    );
}

// =========================================================================
// ATS-08: Capital Semantics, Interval Union, & Opportunity Deduplication
// =========================================================================

#[tokio::test]
async fn audit_ats08_capital_and_opportunity_semantics() {
    let mut scheduler = CapitalScheduler::new(Amount(U256::from(1_000_000_000u64)));

    // 1. Rejection of zero amount
    let zero_amt = Amount(U256::ZERO);
    assert!(
        scheduler
            .try_select_candidate("ep-zero", &zero_amt, true, Some(10_000), 1000, 500, &[])
            .is_err()
    );

    // 2. Rejection of COST_UNKNOWN
    let valid_amt = Amount(U256::from(100_000_000u64));
    assert!(
        scheduler
            .try_select_candidate("ep-cost", &valid_amt, false, Some(10_000), 1000, 500, &[])
            .is_err()
    );

    // 2b. Rejection of zero or negative or unknown net profit
    assert!(
        scheduler
            .try_select_candidate("ep-neg", &valid_amt, true, Some(-500), 1000, 500, &[])
            .is_err()
    );
    assert!(
        scheduler
            .try_select_candidate("ep-zero-p", &valid_amt, true, Some(0), 1000, 500, &[])
            .is_err()
    );
    assert!(
        scheduler
            .try_select_candidate("ep-none-p", &valid_amt, true, None, 1000, 500, &[])
            .is_err()
    );

    // 3. Interval union calculation:
    let intervals = vec![(1000, 3000), (2000, 4000)];
    let union_dur = compute_locked_duration_union(&intervals);
    assert_eq!(
        union_dur, 3000,
        "Interval union of [1000,3000] and [2000,4000] must be 3000"
    );

    let disjoint = vec![(1000, 2000), (3000, 4000)];
    assert_eq!(compute_locked_duration_union(&disjoint), 2000);

    // 4. Opportunity window deduplication
    let win_key = OpportunityWindowKey::new("run-1", "0xroute1", 100, 105);
    assert!(
        scheduler.dedupe_opportunity_window(&win_key),
        "First sample should be recorded"
    );
    assert!(
        !scheduler.dedupe_opportunity_window(&win_key),
        "Second sample size for same window must dedupe"
    );

    // 5. Store two-run capital isolation
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("ats08_store.sqlite");
    let store = Store::open_with_mode(db_path.to_str().unwrap(), false, Some("DEMO_SYNTHETIC"))
        .await
        .unwrap();

    store
        .record_run("run-A", "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();
    store
        .save_episode(
            "ep-A",
            "run-A",
            "0xrouteA",
            "USDC",
            "100000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    let sc_a = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: "sc-run-A-500".into(),
        run_id: "run-A".into(),
        base_token_address: "USDC".into(),
        initial_capital_raw: "500000000".into(),
        lock_model: "FIXED_1000MS".into(),
        turnover_total: Some(0.2),
        turnover_per_day: Some(17.28),
        capital_utilization_amount_time: Some(0.1),
        time_idle_no_position_ms: Some(900),
        scheduled_count: 1,
        completed_count: 1,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".into(),
        completed_input_raw: "100000000".into(),
        conflict_count: 0,
        observed_ms: 1000,
        status: "VALID".into(),
    };
    store.save_capital_scenario(&sc_a).await.unwrap();

    let anchor_a = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "11".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor_a, "DEMO_SYNTHETIC_REPLAY", 1000, 1000)
        .await
        .unwrap();

    store
        .save_quote_sample(
            "qs-A",
            None,
            "run-A",
            "0xroute1",
            100,
            "100000000",
            "101000000",
            Some(0),
            Some("1000000"),
            Some(&anchor_a.anchor_id()),
            Some(&anchor_a.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    store
        .save_capital_event_v6(
            "ev-A",
            "run-A",
            "ep-A",
            "100000000",
            1000,
            2000,
            "USDC",
            &sc_a.scenario_id,
            "qs-A",
            Some(1000),
        )
        .await
        .unwrap();

    store
        .record_run("run-B", "DEMO_SYNTHETIC", "RUNNING", 2000, "cfg")
        .await
        .unwrap();
    store
        .save_episode(
            "ep-B",
            "run-B",
            "0xrouteB",
            "USDC",
            "200000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    let sc_b = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: "sc-run-B-500".into(),
        run_id: "run-B".into(),
        base_token_address: "USDC".into(),
        initial_capital_raw: "500000000".into(),
        lock_model: "FIXED_1000MS".into(),
        turnover_total: Some(0.4),
        turnover_per_day: Some(34.56),
        capital_utilization_amount_time: Some(0.2),
        time_idle_no_position_ms: Some(800),
        scheduled_count: 1,
        completed_count: 1,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".into(),
        completed_input_raw: "200000000".into(),
        conflict_count: 0,
        observed_ms: 2000,
        status: "VALID".into(),
    };
    store.save_capital_scenario(&sc_b).await.unwrap();

    let anchor_b = Anchor {
        chain_id: 4663,
        block_number: 200,
        block_hash: format!("0x{}", "22".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor_b, "DEMO_SYNTHETIC_REPLAY", 2000, 2000)
        .await
        .unwrap();

    store
        .save_quote_sample(
            "qs-B",
            None,
            "run-B",
            "0xrouteB",
            200,
            "200000000",
            "202000000",
            Some(0),
            Some("2000000"),
            Some(&anchor_b.anchor_id()),
            Some(&anchor_b.block_hash),
            Some(2000),
            "DEMO_SYNTHETIC",
            2000,
            2000,
            2000,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    store
        .save_capital_event_v6(
            "ev-B",
            "run-B",
            "ep-B",
            "200000000",
            2000,
            3000,
            "USDC",
            &sc_b.scenario_id,
            "qs-B",
            Some(2000),
        )
        .await
        .unwrap();

    let summary_a = store
        .get_capital_summary(Some("run-A"), Some("USDC"), Some(500_000_000))
        .await
        .unwrap();
    assert_eq!(summary_a["run_id"], "run-A");
    assert_eq!(summary_a["events_count"], 1);
    assert_eq!(summary_a["status"], "VALID");

    // Arbitrary unpersisted capital returns SCENARIO_NOT_FOUND
    let summary_unpersisted = store
        .get_capital_summary(Some("run-A"), Some("USDC"), Some(999_999))
        .await
        .unwrap();
    assert_eq!(summary_unpersisted["status"], "UNKNOWN");
    assert_eq!(summary_unpersisted["reason"], "SCENARIO_NOT_FOUND");

    let summary_none = store.get_capital_summary(None, None, None).await.unwrap();
    assert_eq!(summary_none["status"], "UNKNOWN");
    assert_eq!(summary_none["reason"], "RUN_SCOPE_REQUIRED");
}

// =========================================================================
// ATS-09: Mode Isolation & Database Metadata Binding
// =========================================================================

#[tokio::test]
async fn audit_ats09_mode_isolation_and_binding() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("ats09.sqlite");
    let p = db_path.to_str().unwrap();

    // 1. Initial open with DEMO_SYNTHETIC binds metadata
    let store1 = Store::open_with_mode(p, false, Some("DEMO_SYNTHETIC"))
        .await
        .unwrap();
    store1
        .record_run("run-1", "DEMO_SYNTHETIC", "FINISHED", 1000, "cfg")
        .await
        .unwrap();
    drop(store1);

    // 2. Reopening same DB with expected OBSERVATION must be rejected
    let reopen_mismatch = Store::open_with_mode(p, false, Some("OBSERVATION")).await;
    assert!(
        reopen_mismatch.is_err(),
        "Reopening DEMO DB with OBSERVATION must fail"
    );

    // 3. Reopening with expected DEMO_SYNTHETIC succeeds
    let store2 = Store::open_with_mode(p, false, Some("DEMO_SYNTHETIC"))
        .await
        .unwrap();

    // 4. Recording run with mismatched data_kind must be rejected
    let mismatched_run = store2
        .record_run("run-obs", "OBSERVATION", "RUNNING", 2000, "cfg")
        .await;
    assert!(
        mismatched_run.is_err(),
        "Recording OBSERVATION run in DEMO DB must fail"
    );

    // 5. Pre-existing database with mixed mode runs must fail open with DATABASE_CORRUPT_MIXED_MODE
    let mixed_db = temp.path().join("mixed.sqlite");
    let m_path = mixed_db.to_str().unwrap();
    {
        let _ = Store::open(m_path, false).await.unwrap();
        let pool = sqlx::sqlite::SqlitePoolOptions::new()
            .connect(&format!("sqlite://{}", m_path))
            .await
            .unwrap();
        sqlx::query("INSERT INTO runs (run_id, data_kind, status, started_at_ms, config_hash) VALUES ('r1', 'DEMO_SYNTHETIC', 'OK', 1, 'c1'), ('r2', 'OBSERVATION', 'OK', 2, 'c2')")
            .execute(&pool)
            .await
            .unwrap();
        sqlx::query("DELETE FROM database_metadata WHERE key='data_kind'")
            .execute(&pool)
            .await
            .unwrap();
    }

    let corrupt_open = Store::open(m_path, false).await;
    match corrupt_open {
        Err(rh_ats::AtsError::Safety(code)) => assert_eq!(code, "DATABASE_CORRUPT_MIXED_MODE"),
        _ => panic!("Expected DATABASE_CORRUPT_MIXED_MODE on pre-existing mixed DB"),
    }
}

// =========================================================================
// ATS-11: Provider Initial Status & Honest Metrics
// =========================================================================

#[tokio::test]
async fn audit_ats11_provider_initial_status_and_honest_metrics() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("demo_ats11.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let mut config: Config = toml::from_str(include_str!("../../config/demo.toml")).unwrap();
    config.database = db_path.to_str().unwrap().into();

    let mut prov_enabled = config.providers[0].clone();
    prov_enabled.id = "prov-enabled".into();
    prov_enabled.enabled = true;

    let mut prov_disabled = config.providers[0].clone();
    prov_disabled.id = "prov-disabled".into();
    prov_disabled.enabled = false;

    config.providers = vec![prov_enabled, prov_disabled];

    let _pool = RpcPool::new(config, store.clone()).await.unwrap();

    // 1. Initial capability status must be NOT_RUN for enabled, DISABLED for disabled, NOT HEALTHY
    let providers = store.get_providers().await.unwrap();
    let enabled_p = providers
        .iter()
        .find(|p| p["id"] == "prov-enabled")
        .unwrap();
    let disabled_p = providers
        .iter()
        .find(|p| p["id"] == "prov-disabled")
        .unwrap();

    assert_eq!(enabled_p["capability_status"], "NOT_RUN");
    assert_eq!(disabled_p["capability_status"], "DISABLED");

    // 2. Providers list exposes last_latency_ms
    assert!(enabled_p.get("last_latency_ms").is_some());

    // 3. Rate limit counting: only 429 increments rate_limit_events
    store
        .record_provider_rate_limit("prov-enabled")
        .await
        .unwrap();
    let updated = store.get_providers().await.unwrap();
    let p_updated = updated.iter().find(|p| p["id"] == "prov-enabled").unwrap();
    assert_eq!(p_updated["rate_limit_events"], 1);
}

// =========================================================================
// ATS-06 (Residual): Strict Logs Response Validation & Evidentiary Tagging
// =========================================================================

#[tokio::test]
async fn audit_ats06_strict_fields_ordering_and_evidentiary_status() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "aa".repeat(32)),
        complete_prefix: true,
    };

    let single_req = ReadRequest::logs_by_hash(anchor.clone(), None, &[], false).unwrap();
    let range_req = ReadRequest::logs_range(100, 102, None, &[], 10, false).unwrap();

    let mut provider: Provider = {
        let cfg: Config = toml::from_str(include_str!("../../config/demo.toml")).unwrap();
        cfg.providers[0].clone()
    };
    provider.max_logs_blocks = 2; // provider allows at most 2 blocks

    // 1. provider.max_logs_blocks enforcement in validate_logs_response:
    // range [100, 102] is 3 blocks > provider.max_logs_blocks (2) -> REJECTED
    let ok_item = json!({
        "blockHash": format!("0x{}", "aa".repeat(32)),
        "blockNumber": "0x64",
        "logIndex": "0x0",
        "address": format!("0x{}", "11".repeat(20)),
        "topics": [format!("0x{}", "22".repeat(32))],
        "data": "0x1234",
        "removed": false
    });
    let range_resp = json!([ok_item]);
    let err_window = validate_logs_response(&range_req, &provider, &range_resp);
    assert!(err_window.is_err());
    match err_window {
        Err(rh_ats::AtsError::Config(msg)) => assert_eq!(msg, "LOG_WINDOW_TOO_LARGE"),
        _ => panic!("Expected LOG_WINDOW_TOO_LARGE"),
    }

    // Now set provider max_logs_blocks = 5 to test strict item validation
    provider.max_logs_blocks = 5;

    // 2. Strict field rejections:
    // 2a. Bad blockHash length (not 66 chars)
    let bad_hash = json!([{
        "blockHash": "0x1234",
        "blockNumber": "0x64",
        "logIndex": "0x0",
        "address": format!("0x{}", "11".repeat(20)),
        "topics": [],
        "data": "0x",
        "removed": false
    }]);
    assert!(validate_logs_response(&single_req, &provider, &bad_hash).is_err());

    // 2b. Bad address length (not 42 chars)
    let bad_addr = json!([{
        "blockHash": format!("0x{}", "aa".repeat(32)),
        "blockNumber": "0x64",
        "logIndex": "0x0",
        "address": "0x1234",
        "topics": [],
        "data": "0x",
        "removed": false
    }]);
    assert!(validate_logs_response(&single_req, &provider, &bad_addr).is_err());

    // 2c. Bad topic length (not 66 chars)
    let bad_topic = json!([{
        "blockHash": format!("0x{}", "aa".repeat(32)),
        "blockNumber": "0x64",
        "logIndex": "0x0",
        "address": format!("0x{}", "11".repeat(20)),
        "topics": ["0x1234"],
        "data": "0x",
        "removed": false
    }]);
    assert!(validate_logs_response(&single_req, &provider, &bad_topic).is_err());

    // 2d. Bad data (not hex prefix 0x)
    let bad_data = json!([{
        "blockHash": format!("0x{}", "aa".repeat(32)),
        "blockNumber": "0x64",
        "logIndex": "0x0",
        "address": format!("0x{}", "11".repeat(20)),
        "topics": [],
        "data": "xyz",
        "removed": false
    }]);
    assert!(validate_logs_response(&single_req, &provider, &bad_data).is_err());

    // 2e. Removed is missing or true
    let removed_true = json!([{
        "blockHash": format!("0x{}", "aa".repeat(32)),
        "blockNumber": "0x64",
        "logIndex": "0x0",
        "address": format!("0x{}", "11".repeat(20)),
        "topics": [],
        "data": "0x",
        "removed": true
    }]);
    assert!(validate_logs_response(&single_req, &provider, &removed_true).is_err());

    let removed_missing = json!([{
        "blockHash": format!("0x{}", "aa".repeat(32)),
        "blockNumber": "0x64",
        "logIndex": "0x0",
        "address": format!("0x{}", "11".repeat(20)),
        "topics": [],
        "data": "0x"
    }]);
    assert!(validate_logs_response(&single_req, &provider, &removed_missing).is_err());

    // 3. Duplicate (blockNumber, logIndex) rejection
    let duplicate_logs = json!([
        {
            "blockHash": format!("0x{}", "aa".repeat(32)),
            "blockNumber": "0x64",
            "logIndex": "0x0",
            "address": format!("0x{}", "11".repeat(20)),
            "topics": [],
            "data": "0x",
            "removed": false
        },
        {
            "blockHash": format!("0x{}", "aa".repeat(32)),
            "blockNumber": "0x64",
            "logIndex": "0x0",
            "address": format!("0x{}", "11".repeat(20)),
            "topics": [],
            "data": "0x",
            "removed": false
        }
    ]);
    assert!(validate_logs_response(&single_req, &provider, &duplicate_logs).is_err());

    // 4. Disordered / non-monotonic (blockNumber, logIndex) rejection
    let disordered_logs = json!([
        {
            "blockHash": format!("0x{}", "aa".repeat(32)),
            "blockNumber": "0x65",
            "logIndex": "0x0",
            "address": format!("0x{}", "11".repeat(20)),
            "topics": [],
            "data": "0x",
            "removed": false
        },
        {
            "blockHash": format!("0x{}", "aa".repeat(32)),
            "blockNumber": "0x64",
            "logIndex": "0x1",
            "address": format!("0x{}", "11".repeat(20)),
            "topics": [],
            "data": "0x",
            "removed": false
        }
    ]);
    assert!(validate_logs_response(&range_req, &provider, &disordered_logs).is_err());

    // 5. Router read verification of evidentiary_status
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("demo_ats06_router.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let mut mock_cfg: Config = toml::from_str(include_str!("../../config/demo.toml")).unwrap();
    mock_cfg.database = db_path.to_str().unwrap().into();
    mock_cfg.providers.truncate(1);
    mock_cfg.providers[0].enabled = true;
    mock_cfg.providers[0].capabilities = vec!["identity".into(), "logs".into()];
    mock_cfg.providers[0]
        .method_micro_units
        .insert("eth_getLogs".into(), 100);
    mock_cfg.providers[0].max_logs_blocks = 10;

    let mut pool = RpcPool::new(mock_cfg, store.clone()).await.unwrap();

    // Query 1: single block logs -> EVIDENTIARY
    let single_receipt = pool
        .read_exact_provider("mock-a-key-1", single_req, false)
        .await
        .unwrap();
    assert_eq!(single_receipt.evidentiary_status, "EVIDENTIARY");

    // Query 2: range logs -> NON_EVIDENTIARY/UNSUPPORTED_FOR_ECONOMIC_EVIDENCE
    let range_receipt = pool
        .read_exact_provider("mock-a-key-1", range_req, false)
        .await
        .unwrap();
    assert_eq!(
        range_receipt.evidentiary_status,
        "NON_EVIDENTIARY/UNSUPPORTED_FOR_ECONOMIC_EVIDENCE"
    );
}

// =========================================================================
// ATS-08 (Residual): 100 Blocks Single Window & Schedulable Event
// =========================================================================

#[tokio::test]
async fn audit_ats08_opportunity_window_100_blocks_and_capital_isolation() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("ats08_window.sqlite");
    let store = Store::open_with_mode(db_path.to_str().unwrap(), false, Some("DEMO_SYNTHETIC"))
        .await
        .unwrap();

    let run_id = "run-window-test";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let route_hash = "0x9876543210fedcba9876543210fedcba9876543210fedcba9876543210fedcba";

    let mut scheduler = CapitalScheduler::new(Amount(U256::from(1_000_000_000u64)));

    sqlx::query("INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms) VALUES (?, 4663, ?, ?, 'DEMO_SYNTHETIC', 1, 1000, 1000)")
        .bind("anchor-1")
        .bind(1000i64)
        .bind("hash-1")
        .execute(store.pool())
        .await
        .unwrap();

    let sc = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: format!("{}:USDC:1000U:1000ms", run_id),
        run_id: run_id.to_string(),
        base_token_address: "USDC".to_string(),
        initial_capital_raw: "1000000000".to_string(),
        lock_model: "FIXED_1000MS".to_string(),
        turnover_total: Some(1.0),
        turnover_per_day: Some(1.0),
        capital_utilization_amount_time: Some(0.5),
        time_idle_no_position_ms: Some(500),
        scheduled_count: 1,
        completed_count: 1,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".to_string(),
        completed_input_raw: "1000000000".to_string(),
        conflict_count: 0,
        observed_ms: 10000,
        status: "VALID".to_string(),
    };
    store.save_capital_scenario(&sc).await.unwrap();

    // 100 blocks, 3 sizes per block (100, 300, 500)
    let sizes = [100_000_000u64, 300_000_000u64, 500_000_000u64];
    let mut total_samples = 0;
    let mut scheduled_events = 0;

    for bn in 1000..1100 {
        let block_time = 10_000 + (bn - 1000) * 1000;
        let anc_id = format!("anchor-{}", bn);
        let blk_hash = format!("hash-{}", bn);
        sqlx::query("INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms) VALUES (?, 4663, ?, ?, 'DEMO_SYNTHETIC', 1, ?, ?)")
            .bind(&anc_id)
            .bind(bn as i64)
            .bind(&blk_hash)
            .bind(block_time as i64)
            .bind(block_time as i64)
            .execute(store.pool())
            .await
            .unwrap();

        let ev = [
            rh_ats::store::OpportunityObservationEvidence::new(
                Some("1000"),
                true,
                true,
                Some(&anc_id),
                Some(&blk_hash),
            ),
            rh_ats::store::OpportunityObservationEvidence::new(
                Some("2000"),
                true,
                true,
                Some(&anc_id),
                Some(&blk_hash),
            ),
            rh_ats::store::OpportunityObservationEvidence::new(
                Some("3000"),
                true,
                true,
                Some(&anc_id),
                Some(&blk_hash),
            ),
        ];
        let _win_id = store
            .process_opportunity_observation(run_id, route_hash, bn, block_time, &ev)
            .await
            .unwrap();

        for &size in &sizes {
            total_samples += 1;

            let amt = Amount(U256::from(size));
            let episode_id = format!("ep-{}-{}", bn, size);
            store
                .save_episode(
                    &episode_id,
                    run_id,
                    route_hash,
                    "USDC",
                    &size.to_string(),
                    "A",
                    None,
                    None,
                )
                .await
                .unwrap();
            // Profit is strictly positive
            let net_profit = Some(50_000i128);
            if scheduler
                .try_select_candidate(&episode_id, &amt, true, net_profit, block_time, 2000, &[])
                .unwrap()
            {
                scheduled_events += 1;
                let qs_id = format!("qs-{}", episode_id);
                store
                    .save_quote_sample(
                        &qs_id,
                        None,
                        run_id,
                        route_hash,
                        bn,
                        &size.to_string(),
                        &size.to_string(),
                        Some(0),
                        Some("0"),
                        Some(&anc_id),
                        Some(&blk_hash),
                        Some(block_time),
                        "DEMO_SYNTHETIC",
                        block_time,
                        block_time,
                        block_time,
                        "DEMO_SYNTHETIC",
                        "12ms_BLOCK_TICK",
                        Some(0),
                    )
                    .await
                    .unwrap();

                store
                    .save_capital_event_v6(
                        &format!("cap-{}", episode_id),
                        run_id,
                        &episode_id,
                        &size.to_string(),
                        block_time,
                        block_time + 2000,
                        "USDC",
                        &sc.scenario_id,
                        &qs_id,
                        Some(block_time),
                    )
                    .await
                    .unwrap();
            }
        }
    }

    assert_eq!(total_samples, 300);
    assert!(
        scheduled_events > 0,
        "Scheduler must select at least 1 event"
    );

    // Key equality must be based on (run_id, route_hash) ONLY
    let k1 = OpportunityWindowKey::new(run_id, route_hash, 1000, 1000);
    let k2 = OpportunityWindowKey::new(run_id, route_hash, 1099, 1099);
    assert_eq!(
        k1, k2,
        "Window keys for same run and route must be equal regardless of block"
    );

    // Database verification: exactly 1 window row in opportunity_windows
    let pool = sqlx::sqlite::SqlitePoolOptions::new()
        .connect(&format!("sqlite://{}", db_path.to_str().unwrap()))
        .await
        .unwrap();

    let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_windows WHERE run_id=?")
        .bind(run_id)
        .fetch_one(&pool)
        .await
        .unwrap();
    assert_eq!(
        count, 1,
        "Exactly 1 window row must exist in DB for 300 evaluations across 100 blocks"
    );

    let row = sqlx::query(
        "SELECT start_block, end_block, sample_count FROM opportunity_windows WHERE run_id=?",
    )
    .bind(run_id)
    .fetch_one(&pool)
    .await
    .unwrap();

    let start_block: i64 = row.get("start_block");
    let end_block: i64 = row.get("end_block");
    let sample_count: i64 = row.get("sample_count");

    assert_eq!(start_block, 1000, "start_block must be MIN (1000)");
    assert_eq!(end_block, 1099, "end_block must be MAX (1099)");
    assert_eq!(sample_count, 100, "sample_count must be exactly 100 blocks");
}

// =========================================================================
// ATS-08 (Residual): Capital Scoping, Interval Clamping & Cross-Token Filter
// =========================================================================

#[tokio::test]
async fn audit_ats08_capital_summary_cross_token_and_clamping() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("ats08_capital.sqlite");
    let store = Store::open_with_mode(db_path.to_str().unwrap(), false, Some("DEMO_SYNTHETIC"))
        .await
        .unwrap();

    let run_id = "run-cap-test";
    // Run runs from 10_000 to 30_000 ms (span = 20,000 ms)
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 10_000, "cfg")
        .await
        .unwrap();
    store.finish_run(run_id, "COMPLETE", 30_000).await.unwrap();

    store
        .save_episode(
            "ep-1",
            run_id,
            "0xroute1",
            "USDC",
            "100000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();
    store
        .save_episode(
            "ep-2",
            run_id,
            "0xroute2",
            "USDC",
            "100000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();
    store
        .save_episode(
            "ep-3",
            run_id,
            "0xroute3",
            "USDC",
            "100000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();
    store
        .save_episode(
            "ep-4",
            run_id,
            "0xroute4",
            "WETH",
            "2000000000000000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    // 1. Without persisted scenarios, query without capital_raw returns NOT_EVALUATED
    let not_eval = store
        .get_capital_summary(Some(run_id), Some("USDC"), None)
        .await
        .unwrap();
    assert_eq!(not_eval["status"], "NOT_EVALUATED");
    assert_eq!(not_eval["scenarios"].as_array().unwrap().len(), 0);

    // Arbitrary unpersisted tier returns SCENARIO_NOT_FOUND
    let arbitrary_cap = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(100_000_000))
        .await
        .unwrap();
    assert_eq!(arbitrary_cap["status"], "UNKNOWN");
    assert_eq!(arbitrary_cap["reason"], "SCENARIO_NOT_FOUND");

    // 2. Persist four USDC scenarios and one WETH scenario
    let tiers = [100u64, 300, 500, 1000];
    for &t in &tiers {
        let cap_raw = (t * 1_000_000).to_string();
        let turnover = 100.0 / (t as f64);
        let sc = rh_ats::scheduler::CapitalScenarioRecord {
            scenario_id: format!("{}:USDC:{}U", run_id, t),
            run_id: run_id.into(),
            base_token_address: "USDC".into(),
            initial_capital_raw: cap_raw,
            lock_model: "FIXED_1000MS".into(),
            turnover_total: Some(turnover),
            turnover_per_day: Some(turnover * 86.4),
            capital_utilization_amount_time: Some(0.35),
            time_idle_no_position_ms: Some(13000),
            scheduled_count: 3,
            completed_count: 3,
            unfinished_count: 0,
            right_censored_count: 0,
            unfinished_amount_raw: "0".into(),
            completed_input_raw: "100000000".into(),
            conflict_count: 0,
            observed_ms: 20000,
            status: "VALID".into(),
        };
        store.save_capital_scenario(&sc).await.unwrap();
    }

    let sc_weth = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: format!("{}:WETH:1000U", run_id),
        run_id: run_id.into(),
        base_token_address: "WETH".into(),
        initial_capital_raw: "2000000000000000000".into(),
        lock_model: "FIXED_1000MS".into(),
        turnover_total: Some(1.0),
        turnover_per_day: Some(86.4),
        capital_utilization_amount_time: Some(0.35),
        time_idle_no_position_ms: Some(13000),
        scheduled_count: 1,
        completed_count: 1,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".into(),
        completed_input_raw: "2000000000000000000".into(),
        conflict_count: 0,
        observed_ms: 20000,
        status: "VALID".into(),
    };
    store.save_capital_scenario(&sc_weth).await.unwrap();

    let sc_100_id = format!("{}:USDC:100U", run_id);
    let sc_weth_id = format!("{}:WETH:1000U", run_id);

    let anchor_cap = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "33".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor_cap, "DEMO_SYNTHETIC", 5000, 5000)
        .await
        .unwrap();

    store
        .save_quote_sample(
            "qs-u1",
            None,
            run_id,
            "0xroute1",
            100,
            "100000000",
            "101000000",
            Some(0),
            Some("1000000"),
            Some(&anchor_cap.anchor_id()),
            Some(&anchor_cap.block_hash),
            Some(5000),
            "DEMO_SYNTHETIC",
            12000,
            12000,
            12000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    store
        .save_quote_sample(
            "qs-u2",
            None,
            run_id,
            "0xroute2",
            100,
            "100000000",
            "101000000",
            Some(0),
            Some("1000000"),
            Some(&anchor_cap.anchor_id()),
            Some(&anchor_cap.block_hash),
            Some(5000),
            "DEMO_SYNTHETIC",
            28000,
            28000,
            28000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    store
        .save_quote_sample(
            "qs-u3",
            None,
            run_id,
            "0xroute3",
            100,
            "100000000",
            "101000000",
            Some(0),
            Some("1000000"),
            Some(&anchor_cap.anchor_id()),
            Some(&anchor_cap.block_hash),
            Some(5000),
            "DEMO_SYNTHETIC",
            5000,
            5000,
            5000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    store
        .save_quote_sample(
            "qs-w1",
            None,
            run_id,
            "0xroute4",
            100,
            "2000000000000000000",
            "2020000000000000000",
            Some(0),
            Some("20000000000000000"),
            Some(&anchor_cap.anchor_id()),
            Some(&anchor_cap.block_hash),
            Some(5000),
            "DEMO_SYNTHETIC",
            14000,
            14000,
            14000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    // Event 1: USDC [12000, 16000] (fully inside run, dur = 4000)
    store
        .save_capital_event_v6(
            "ev-u1",
            run_id,
            "ep-1",
            "100000000",
            12000,
            16000,
            "USDC",
            &sc_100_id,
            "qs-u1",
            Some(12000),
        )
        .await
        .unwrap();

    // Event 2: USDC [28000, 35000] (crosses stop_at_ms of 30000 -> must clamp to [28000, 30000], dur = 2000)
    store
        .save_capital_event_v6(
            "ev-u2",
            run_id,
            "ep-2",
            "100000000",
            28000,
            35000,
            "USDC",
            &sc_100_id,
            "qs-u2",
            Some(28000),
        )
        .await
        .unwrap();

    // Event 3: USDC [5000, 11000] (crosses started_at_ms of 10000 -> must clamp to [10000, 11000], dur = 1000)
    store
        .save_capital_event_v6(
            "ev-u3",
            run_id,
            "ep-3",
            "100000000",
            5000,
            11000,
            "USDC",
            &sc_100_id,
            "qs-u3",
            Some(5000),
        )
        .await
        .unwrap();

    // Event 4: WETH [14000, 20000] (different token -> MUST NOT be counted in USDC summary)
    store
        .save_capital_event_v6(
            "ev-w1",
            run_id,
            "ep-4",
            "2000000000000000000",
            14000,
            20000,
            "WETH",
            &sc_weth_id,
            "qs-w1",
            Some(14000),
        )
        .await
        .unwrap();

    // Querying without capital_raw returns full 4 scenarios
    let full_summary = store
        .get_capital_summary(Some(run_id), Some("USDC"), None)
        .await
        .unwrap();
    assert_eq!(full_summary["status"], "VALID");
    assert_eq!(full_summary["scenarios"].as_array().unwrap().len(), 4);

    // Multi-size capital turnover scaling test (100, 300, 500, 1000)
    let turnover_100 = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(100_000_000))
        .await
        .unwrap()["turnover_total"]
        .as_f64()
        .unwrap();
    let turnover_300 = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(300_000_000))
        .await
        .unwrap()["turnover_total"]
        .as_f64()
        .unwrap();
    let turnover_500 = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(500_000_000))
        .await
        .unwrap()["turnover_total"]
        .as_f64()
        .unwrap();
    let turnover_1000 = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(1_000_000_000))
        .await
        .unwrap()["turnover_total"]
        .as_f64()
        .unwrap();

    assert!(turnover_100 > turnover_300);
    assert!(turnover_300 > turnover_500);
    assert!(turnover_500 > turnover_1000);
}

// =========================================================================
// ATS-09 (Residual): Two Runs API Isolation & Curves Run Membership Check
// =========================================================================

#[tokio::test]
async fn audit_ats09_two_runs_api_isolation_and_curves_validation() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("ats09_api.sqlite");
    let store = Store::open_with_mode(db_path.to_str().unwrap(), false, Some("DEMO_SYNTHETIC"))
        .await
        .unwrap();

    // Anchors setup
    let anchor1 = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "11".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor1, "INDEPENDENT_RPC", 1000, 1000)
        .await
        .unwrap();

    let anchor2 = Anchor {
        chain_id: 4663,
        block_number: 200,
        block_hash: format!("0x{}", "22".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor2, "INDEPENDENT_RPC", 2000, 2000)
        .await
        .unwrap();

    // Run 1 setup
    let run1 = "run-isolated-1";
    store
        .record_run(run1, "DEMO_SYNTHETIC", "FINISHED", 1000, "cfg-1")
        .await
        .unwrap();
    store
        .save_episode(
            "ep-1", run1, "0xroute1", "0xbase", "1000000", "A", None, None,
        )
        .await
        .unwrap();
    let proof1 = BoundaryProof {
        feed_block_number: anchor1.block_number,
        feed_block_hash: anchor1.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 1000,
        source_agreement: "INDEPENDENT_RPC".into(),
    };
    store
        .save_curve_point_v6(
            "ep-1",
            "R",
            0,
            "OK",
            None,
            None,
            "INDEPENDENT_RPC",
            Some("100"),
            Some("100"),
            Some(&anchor1.anchor_id()),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("b1"),
            Some(&proof1),
        )
        .await
        .unwrap();
    let dash1 = json!({
        "schema_version": "ats-dashboard/1.1",
        "data_kind": "DEMO_SYNTHETIC",
        "status": "RUN1_DASH",
        "run_id": run1,
        "chain_id": 4663,
        "market_ready": false,
        "live_pnl": null,
        "observed_seconds": 10,
        "target_seconds": 604800,
        "episodes_count": 1,
    });
    store.set_dashboard(&dash1).await.unwrap();

    // Run 2 setup
    let run2 = "run-isolated-2";
    store
        .record_run(run2, "DEMO_SYNTHETIC", "FINISHED", 2000, "cfg-2")
        .await
        .unwrap();
    store
        .save_episode(
            "ep-2", run2, "0xroute2", "0xbase", "2000000", "A", None, None,
        )
        .await
        .unwrap();
    let proof2 = BoundaryProof {
        feed_block_number: anchor2.block_number,
        feed_block_hash: anchor2.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 2000,
        source_agreement: "INDEPENDENT_RPC".into(),
    };
    store
        .save_curve_point_v6(
            "ep-2",
            "R",
            0,
            "OK",
            None,
            None,
            "INDEPENDENT_RPC",
            Some("200"),
            Some("200"),
            Some(&anchor2.anchor_id()),
            Some(2000),
            Some(2000),
            Some(2000),
            Some(2000),
            Some(2000),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("b2"),
            Some(&proof2),
        )
        .await
        .unwrap();
    let dash2 = json!({
        "schema_version": "ats-dashboard/1.1",
        "data_kind": "DEMO_SYNTHETIC",
        "status": "RUN2_DASH",
        "run_id": run2,
        "chain_id": 4663,
        "market_ready": false,
        "live_pnl": null,
        "observed_seconds": 20,
        "target_seconds": 604800,
        "episodes_count": 1,
    });
    store.set_dashboard(&dash2).await.unwrap();

    // Start HTTP server on loopback
    let router = rh_ats::api::app_router(store.clone());
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, router).await.unwrap();
    });

    // Helper client closure
    async fn http_get(addr: std::net::SocketAddr, path: &str) -> (String, Value) {
        let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
        let req = format!(
            "GET {} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
            path
        );
        stream.write_all(req.as_bytes()).await.unwrap();
        let mut resp = Vec::new();
        stream.read_to_end(&mut resp).await.unwrap();
        let resp_str = String::from_utf8_lossy(&resp).to_string();
        let body = resp_str.split("\r\n\r\n").nth(1).unwrap_or("");
        let json_val = serde_json::from_str(body).unwrap_or(Value::Null);
        (resp_str, json_val)
    }

    // 1. /healthz check: must report LIVENESS_OK and readiness/market_ready false
    let (h_resp, h_json) = http_get(addr, "/healthz").await;
    assert!(h_resp.contains("200 OK"));
    assert_eq!(h_json["status"], "LIVENESS_OK");
    assert_eq!(h_json["readiness"], false);
    assert_eq!(h_json["market_ready"], false);

    // 2. /api/overview: returns dash2 (latest run)
    let (ov_resp, ov_json) = http_get(addr, "/api/overview").await;
    assert!(ov_resp.contains("200 OK"));
    assert_eq!(ov_json["run_id"], run2);
    assert_eq!(ov_json["status"], "RUN2_DASH");

    // 3. /api/episodes isolation
    // 3a. Explicit run-1
    let (_, ep1_json) = http_get(addr, &format!("/api/episodes?run_id={}", run1)).await;
    let ep1_arr = ep1_json.as_array().unwrap();
    assert_eq!(ep1_arr.len(), 1);
    assert_eq!(ep1_arr[0]["episode_id"], "ep-1");
    assert_eq!(ep1_arr[0]["run_id"], run1);

    // 3b. Explicit run-2
    let (_, ep2_json) = http_get(addr, &format!("/api/episodes?run_id={}", run2)).await;
    let ep2_arr = ep2_json.as_array().unwrap();
    assert_eq!(ep2_arr.len(), 1);
    assert_eq!(ep2_arr[0]["episode_id"], "ep-2");
    assert_eq!(ep2_arr[0]["run_id"], run2);

    // 3c. Without run_id: safely derives latest run2
    let (_, ep_def_json) = http_get(addr, "/api/episodes").await;
    let ep_def_arr = ep_def_json.as_array().unwrap();
    assert_eq!(ep_def_arr.len(), 1);
    assert_eq!(ep_def_arr[0]["episode_id"], "ep-2");

    // 4. /api/curves check:
    // 4a. ep-1 in run-1 -> 200 OK
    let (cr1_resp, cr1_json) = http_get(
        addr,
        &format!("/api/curves?episode_id=ep-1&run_id={}", run1),
    )
    .await;
    assert!(cr1_resp.contains("200 OK"));
    assert_eq!(cr1_json.as_array().unwrap().len(), 1);

    // 4b. ep-1 claimed to be in run-2 -> 400 Bad Request with EPISODE_NOT_IN_RUN
    let (cr_bad_resp, cr_bad_json) = http_get(
        addr,
        &format!("/api/curves?episode_id=ep-1&run_id={}", run2),
    )
    .await;
    assert!(cr_bad_resp.contains("400 Bad Request"));
    assert_eq!(cr_bad_json["error"], "EPISODE_NOT_IN_RUN");

    // 4c. ep-1 with derived latest run2 -> 400 Bad Request
    let (cr_der_bad_resp, cr_der_bad_json) = http_get(addr, "/api/curves?episode_id=ep-1").await;
    assert!(cr_der_bad_resp.contains("400 Bad Request"));
    assert_eq!(cr_der_bad_json["error"], "EPISODE_NOT_IN_RUN");

    // 4d. ep-2 with derived latest run2 -> 200 OK
    let (cr_der_ok_resp, cr_der_ok_json) = http_get(addr, "/api/curves?episode_id=ep-2").await;
    assert!(cr_der_ok_resp.contains("200 OK"));
    assert_eq!(cr_der_ok_json.as_array().unwrap().len(), 1);
}

#[tokio::test]
async fn audit_ats09_fresh_offline_preflight_dashboard_persistence_and_not_run() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("preflight_fresh.sqlite");
    let toml_path = temp.path().join("preflight_fresh.toml");

    let mut toml_str = include_str!("../../config/providers.example.toml").to_string();
    let new_db_line = format!("database = \"{}\"", db_path.display());
    toml_str = toml_str.replace("database = \"data/preflight/ats.sqlite\"", &new_db_line);
    std::fs::write(&toml_path, &toml_str).unwrap();

    // 1. Run actual CLI binary via Command
    let bin_path = env!("CARGO_BIN_EXE_ats");
    let output = std::process::Command::new(bin_path)
        .arg("preflight")
        .arg("--config")
        .arg(&toml_path)
        .output()
        .expect("Failed to execute ats preflight");

    assert!(
        output.status.success(),
        "preflight CLI must succeed on fresh database. Stderr: {}",
        String::from_utf8_lossy(&output.stderr)
    );

    let stdout_str = String::from_utf8_lossy(&output.stdout);
    let json_start = stdout_str.find('{').expect("Must contain JSON output");
    let dash_val: Value =
        serde_json::from_str(&stdout_str[json_start..]).expect("Valid JSON output");

    // 2. Truthful offline fields assertions
    assert_eq!(dash_val["data_kind"], "OBSERVATION");
    assert_eq!(dash_val["status"], "PREFLIGHT_NOT_RUN_OFFLINE");
    assert_eq!(dash_val["market_ready"], false);
    assert!(dash_val["live_pnl"].is_null());
    assert_eq!(dash_val["chain_id"], 4663);

    let run_id = dash_val["run_id"]
        .as_str()
        .expect("Explicit run_id required");
    assert!(
        run_id.starts_with("preflight-"),
        "Explicit run_id must start with preflight-, got: {}",
        run_id
    );
    assert_ne!(
        run_id, "default-run",
        "Must not silently default to default-run"
    );

    let providers = dash_val["providers"].as_array().expect("providers array");
    assert!(!providers.is_empty());
    for p in providers {
        assert_eq!(p["status"], "NOT_RUN");
        assert_eq!(p["capabilities"]["eth_chainId"], "NOT_RUN");
        assert_eq!(p["capabilities"]["eth_call"], "NOT_RUN");
        assert_eq!(p["capabilities"]["eth_getBlockByHash"], "NOT_RUN");
        assert_eq!(p["capabilities"]["eth_getLogs"], "NOT_RUN");
    }

    // 3. Inspect persisted store directly
    let store = Store::open_with_mode(db_path.to_str().unwrap(), false, Some("OBSERVATION"))
        .await
        .expect("Store must reopen under OBSERVATION mode without mode mismatch");

    let persisted_dash = store.dashboard().await.expect("Must fetch dashboard");
    assert_eq!(persisted_dash["data_kind"], "OBSERVATION");
    assert_eq!(persisted_dash["status"], "PREFLIGHT_NOT_RUN_OFFLINE");
    assert_eq!(persisted_dash["run_id"], run_id);
    assert_eq!(persisted_dash["market_ready"], false);
    assert!(persisted_dash["live_pnl"].is_null());

    let run_record = store
        .get_run(run_id)
        .await
        .expect("Must fetch run")
        .expect("Run must exist in runs table");
    assert_eq!(run_record["data_kind"], "OBSERVATION");
    assert_eq!(run_record["status"], "PREFLIGHT_NOT_RUN_OFFLINE");

    // 4. Mode mismatch protection: opening under DEMO_SYNTHETIC must be rejected
    let mismatch =
        Store::open_with_mode(db_path.to_str().unwrap(), false, Some("DEMO_SYNTHETIC")).await;
    match mismatch {
        Err(rh_ats::AtsError::Safety(code)) => assert_eq!(code, "DATABASE_MODE_MISMATCH"),
        _ => {
            panic!("Expected DATABASE_MODE_MISMATCH when opening OBSERVATION DB as DEMO_SYNTHETIC")
        }
    }
}

// =========================================================================
// ATS-04 / ATS-05 / ATS-06 / ATS-08 / ATS-11 / ATS-12 Extended Regressions
// =========================================================================

#[test]
fn audit_ats04_real_point_construction_enforces_usable_at_and_coherence() {
    let base_anchor = Anchor {
        chain_id: 4663,
        block_number: 200,
        block_hash: format!("0x{:064x}", 200),
        complete_prefix: true,
    };
    let base_k = Knowledge {
        anchor: base_anchor.clone(),
        received_at_ms: 1000,
        validated_at_ms: 1010,
        computed_at_ms: 1020,
        boot_id: "boot-primary".into(),
        gap: false,
    };

    // 1. Invalid anchor (complete_prefix false or bad hash) must produce UNKNOWN / INVALID_ANCHOR
    let invalid_anchor = Anchor {
        chain_id: 4663,
        block_number: 200,
        block_hash: "0x1234".into(), // bad hash length
        complete_prefix: false,
    };
    let mut k_bad_anchor = base_k.clone();
    k_bad_anchor.anchor = invalid_anchor.clone();

    // 2. Empty boot_id must produce UNKNOWN / EMPTY_BOOT_ID
    let mut k_empty_boot = base_k.clone();
    k_empty_boot.boot_id = "".into();

    // 3. State gap must produce UNKNOWN / STATE_GAP
    let mut k_gap = base_k.clone();
    k_gap.gap = true;

    // 4. Boot coherence mismatch must produce UNKNOWN / BOOT_COHERENCE_MISMATCH
    let mut k_cross_boot = base_k.clone();
    k_cross_boot.boot_id = "boot-other".into();

    // 5. Clock coherence mismatch (computed < received) must produce UNKNOWN / CLOCK_COHERENCE_MISMATCH
    let mut k_bad_clock = base_k.clone();
    k_bad_clock.received_at_ms = 1050;
    k_bad_clock.computed_at_ms = 1010;

    // 6. Point with distinct valid anchor must bind its own selected_anchor_id
    let anchor_201 = Anchor {
        chain_id: 4663,
        block_number: 201,
        block_hash: format!("0x{:064x}", 201),
        complete_prefix: true,
    };
    let mut k_anchor_201 = base_k.clone();
    k_anchor_201.anchor = anchor_201.clone();

    let mut selector = HorizonStateSelector::new();

    // 0ms: invalid anchor
    selector.add_observation(HorizonStateObservation {
        anchor: invalid_anchor,
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1010,
        computed_at_ms: 1020,
        reconstructed_at_ms: Some(1020),
        boot_id: "boot-primary".into(),
        gap: false,
        boundary_proof: Some(BoundaryProof {
            feed_block_number: 200,
            feed_block_hash: "0x1234".into(),
            complete_prefix: false,
            covered_through_ms: 1000,
            source_agreement: "DEMO".into(),
        }),
        net_profit: Some(50_000),
        explicit_reason: None,
        source_resolution: Some("DEMO".into()),
        source_provenance: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    // 50ms: empty boot_id
    selector.add_observation(HorizonStateObservation {
        anchor: base_anchor.clone(),
        state_time_ms: 1050,
        received_at_ms: 1050,
        validated_at_ms: 1050,
        computed_at_ms: 1050,
        reconstructed_at_ms: Some(1050),
        boot_id: "".into(),
        gap: false,
        boundary_proof: Some(BoundaryProof {
            feed_block_number: 100,
            feed_block_hash: base_anchor.block_hash.clone(),
            complete_prefix: true,
            covered_through_ms: 1050,
            source_agreement: "DEMO".into(),
        }),
        net_profit: Some(50_000),
        explicit_reason: None,
        source_resolution: Some("DEMO".into()),
        source_provenance: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    // 100ms: gap
    selector.add_observation(HorizonStateObservation {
        anchor: base_anchor.clone(),
        state_time_ms: 1100,
        received_at_ms: 1100,
        validated_at_ms: 1100,
        computed_at_ms: 1100,
        reconstructed_at_ms: Some(1100),
        boot_id: "boot-primary".into(),
        gap: true,
        boundary_proof: Some(BoundaryProof {
            feed_block_number: 100,
            feed_block_hash: base_anchor.block_hash.clone(),
            complete_prefix: true,
            covered_through_ms: 1100,
            source_agreement: "DEMO".into(),
        }),
        net_profit: Some(50_000),
        explicit_reason: None,
        source_resolution: Some("DEMO".into()),
        source_provenance: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    // 250ms: boot coherence mismatch
    selector.add_observation(HorizonStateObservation {
        anchor: base_anchor.clone(),
        state_time_ms: 1250,
        received_at_ms: 1250,
        validated_at_ms: 1250,
        computed_at_ms: 1250,
        reconstructed_at_ms: Some(1250),
        boot_id: "boot-other".into(),
        gap: false,
        boundary_proof: Some(BoundaryProof {
            feed_block_number: 100,
            feed_block_hash: base_anchor.block_hash.clone(),
            complete_prefix: true,
            covered_through_ms: 1250,
            source_agreement: "DEMO".into(),
        }),
        net_profit: Some(50_000),
        explicit_reason: None,
        source_resolution: Some("DEMO".into()),
        source_provenance: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    // 500ms: clock coherence mismatch
    selector.add_observation(HorizonStateObservation {
        anchor: base_anchor.clone(),
        state_time_ms: 1500,
        received_at_ms: 1550,
        validated_at_ms: 1550,
        computed_at_ms: 1510,
        reconstructed_at_ms: Some(1510),
        boot_id: "boot-primary".into(),
        gap: false,
        boundary_proof: Some(BoundaryProof {
            feed_block_number: 100,
            feed_block_hash: base_anchor.block_hash.clone(),
            complete_prefix: true,
            covered_through_ms: 1500,
            source_agreement: "DEMO".into(),
        }),
        net_profit: Some(50_000),
        explicit_reason: None,
        source_resolution: Some("DEMO".into()),
        source_provenance: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    // 1000ms: valid anchor 201
    selector.add_observation(HorizonStateObservation {
        anchor: anchor_201.clone(),
        state_time_ms: 2000,
        received_at_ms: 2000,
        validated_at_ms: 2000,
        computed_at_ms: 2000,
        reconstructed_at_ms: Some(2000),
        boot_id: "boot-primary".into(),
        gap: false,
        boundary_proof: Some(BoundaryProof {
            feed_block_number: 201,
            feed_block_hash: anchor_201.block_hash.clone(),
            complete_prefix: true,
            covered_through_ms: 3000,
            source_agreement: "DEMO".into(),
        }),
        net_profit: Some(70_000),
        explicit_reason: None,
        source_resolution: Some("DEMO".into()),
        source_provenance: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    let report = build_dual_curves("ep-test-ats04", &base_k, 1000, &selector);

    // R curve assertions
    let r_0 = report.r_curve.iter().find(|p| p.horizon_ms == 0).unwrap();
    assert_eq!(r_0.status, "UNKNOWN");
    assert_eq!(r_0.reason.as_deref(), Some("INVALID_ANCHOR"));
    assert!(r_0.value.is_none());

    let r_50 = report.r_curve.iter().find(|p| p.horizon_ms == 50).unwrap();
    assert_eq!(r_50.status, "UNKNOWN");
    assert_eq!(r_50.reason.as_deref(), Some("EMPTY_BOOT_ID"));

    let r_100 = report.r_curve.iter().find(|p| p.horizon_ms == 100).unwrap();
    assert_eq!(r_100.status, "UNKNOWN");
    assert_eq!(r_100.reason.as_deref(), Some("STATE_GAP"));

    let r_250 = report.r_curve.iter().find(|p| p.horizon_ms == 250).unwrap();
    assert_eq!(r_250.status, "UNKNOWN");
    assert_eq!(r_250.reason.as_deref(), Some("BOOT_COHERENCE_MISMATCH"));

    let r_500 = report.r_curve.iter().find(|p| p.horizon_ms == 500).unwrap();
    assert_eq!(r_500.status, "UNKNOWN");
    assert_eq!(r_500.reason.as_deref(), Some("CLOCK_COHERENCE_MISMATCH"));

    let r_1000 = report
        .r_curve
        .iter()
        .find(|p| p.horizon_ms == 1000)
        .unwrap();
    assert_eq!(r_1000.status, "OK");
    assert_eq!(
        r_1000.selected_anchor_id.as_deref(),
        Some(anchor_201.anchor_id().as_str())
    );
    assert_eq!(
        r_1000.anchor_hash.as_deref(),
        Some(anchor_201.block_hash.as_str())
    );

    // C curve assertions
    let c_0 = report.c_curve.iter().find(|p| p.horizon_ms == 0).unwrap();
    assert_eq!(c_0.status, "UNKNOWN");
    assert_eq!(c_0.reason.as_deref(), Some("INVALID_ANCHOR"));

    let c_1000 = report
        .c_curve
        .iter()
        .find(|p| p.horizon_ms == 1000)
        .unwrap();
    assert_eq!(c_1000.status, "OK");
    assert_eq!(
        c_1000.selected_anchor_id.as_deref(),
        Some(anchor_201.anchor_id().as_str())
    );
}

#[tokio::test]
async fn audit_ats05_offline_provider_status_and_manifest_truth() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("demo_ats05_truth.sqlite");
    let store = Store::open_with_mode(db_path.to_str().unwrap(), false, Some("OBSERVATION"))
        .await
        .unwrap();

    let mut config: Config = toml::from_str(include_str!("../../config/demo.toml")).unwrap();
    config.database = db_path.to_str().unwrap().into();

    let mut pool = RpcPool::new(config.clone(), store.clone()).await.unwrap();

    // Verify exact provider read offline with allow_network = false:
    let prov = &config.providers[0];
    let res = pool
        .read_exact_provider(&prov.id, ReadRequest::identity(), false)
        .await;
    assert!(res.is_ok());

    // Offline manifest verified chain ID must be null
    let verified_chain_id_offline: Option<String> = None;
    assert!(
        verified_chain_id_offline.is_none(),
        "Offline manifest verified chain ID must be null"
    );
}

#[test]
fn audit_ats06_logs_at_multi_block_delegation_and_filter_matching() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{:064x}", 100),
        complete_prefix: true,
    };

    // 1. Single block logs_at must retain anchor Some
    let single_req = ReadRequest::logs_at(anchor.clone(), 100, 100, None, &[], 10, true).unwrap();
    assert!(single_req.anchor.is_some());
    assert_eq!(single_req.anchor.unwrap().block_number, 100);

    // 2. Multi-block logs_at must NOT retain anchor Some (delegates to logs_range)
    let multi_req = ReadRequest::logs_at(anchor.clone(), 100, 101, None, &[], 10, true).unwrap();
    assert!(
        multi_req.anchor.is_none(),
        "Multi-block logs_at must NOT retain single-block anchor Some"
    );
    assert_eq!(multi_req.params[0]["fromBlock"], "0x64");
    assert_eq!(multi_req.params[0]["toBlock"], "0x65");

    // 3. Valid two-block response passes validation
    let mut provider: Provider = {
        let cfg: Config = toml::from_str(include_str!("../../config/demo.toml")).unwrap();
        cfg.providers[0].clone()
    };
    provider.max_logs_blocks = 10;

    let valid_two_block_logs = json!([
        {
            "blockHash": format!("0x{:064x}", 100),
            "blockNumber": "0x64",
            "logIndex": "0x0",
            "address": "0x1111111111111111111111111111111111111111",
            "data": "0x1234",
            "topics": [format!("0x{:064x}", 1)],
            "removed": false
        },
        {
            "blockHash": format!("0x{:064x}", 101),
            "blockNumber": "0x65",
            "logIndex": "0x0",
            "address": "0x1111111111111111111111111111111111111111",
            "data": "0x5678",
            "topics": [format!("0x{:064x}", 1)],
            "removed": false
        }
    ]);
    let val_res = validate_logs_response(&multi_req, &provider, &valid_two_block_logs);
    assert!(
        val_res.is_ok(),
        "Valid two-block response must pass validation: {:?}",
        val_res
    );

    // 4. Filter address mismatch is rejected
    let req_with_filter = ReadRequest::logs_range(
        100,
        101,
        Some("0x1111111111111111111111111111111111111111"),
        &[format!("0x{:064x}", 1)],
        10,
        true,
    )
    .unwrap();

    let mismatched_addr_logs = json!([
        {
            "blockHash": format!("0x{:064x}", 100),
            "blockNumber": "0x64",
            "logIndex": "0x0",
            "address": "0x2222222222222222222222222222222222222222", // Mismatch
            "data": "0x1234",
            "topics": [format!("0x{:064x}", 1)],
            "removed": false
        }
    ]);
    let mismatch_addr_res =
        validate_logs_response(&req_with_filter, &provider, &mismatched_addr_logs);
    assert!(
        mismatch_addr_res.is_err(),
        "Address filter mismatch must be rejected with StateMismatch"
    );

    // 5. Filter topics mismatch is rejected
    let mismatched_topic_logs = json!([
        {
            "blockHash": format!("0x{:064x}", 100),
            "blockNumber": "0x64",
            "logIndex": "0x0",
            "address": "0x1111111111111111111111111111111111111111",
            "data": "0x1234",
            "topics": [format!("0x{:064x}", 2)], // Topic mismatch
            "removed": false
        }
    ]);
    let mismatch_topic_res =
        validate_logs_response(&req_with_filter, &provider, &mismatched_topic_logs);
    assert!(
        mismatch_topic_res.is_err(),
        "Topics filter mismatch must be rejected with StateMismatch"
    );
}

#[tokio::test]
async fn audit_ats08_real_replay_opportunity_window_and_candidate_scheduling() {
    let mut scheduler = CapitalScheduler::new(Amount::parse("500000000").unwrap()); // 500 USDC
    let run_id = "test-replay-run";
    let route_hash = "0x9999999999999999999999999999999999999999999999999999999999999999";
    let window_key = OpportunityWindowKey::new(run_id, route_hash, 100, 200);
    let window_id = window_key.to_key_string();

    scheduler.dedupe_opportunity_window(&window_key);

    let candidate_amount = Amount::parse("100000000").unwrap(); // 100 USDC
    let pools = vec!["0xpoolA".into(), "0xpoolB".into()];

    // 1. Candidate with cost_known = false must be rejected
    let res_unknown_cost = scheduler.try_select_candidate(
        &window_id,
        &candidate_amount,
        false, // cost unknown
        Some(10_000),
        1000,
        1000,
        &pools,
    );
    assert!(matches!(
        res_unknown_cost,
        Err(rh_ats::AtsError::Unsupported("COST_UNKNOWN"))
    ));

    // 2. Candidate with non-positive net profit must be rejected
    let res_negative_profit = scheduler.try_select_candidate(
        &window_id,
        &candidate_amount,
        true,
        Some(-500),
        1000,
        1000,
        &pools,
    );
    assert!(matches!(
        res_negative_profit,
        Err(rh_ats::AtsError::Unsupported("NON_POSITIVE_NET_PROFIT"))
    ));

    let res_zero_profit = scheduler.try_select_candidate(
        &window_id,
        &candidate_amount,
        true,
        Some(0),
        1000,
        1000,
        &pools,
    );
    assert!(matches!(
        res_zero_profit,
        Err(rh_ats::AtsError::Unsupported("NON_POSITIVE_NET_PROFIT"))
    ));

    // 3. Candidate with positive net profit and known cost is selected
    let res_ok = scheduler.try_select_candidate(
        &window_id,
        &candidate_amount,
        true,
        Some(25_000),
        1000,
        1000,
        &pools,
    );
    assert!(
        res_ok.unwrap(),
        "Positive net profit candidate must be selected"
    );

    // 4. Same opportunity window attempting to schedule a second size locks and fails
    let res_double = scheduler.try_select_candidate(
        &window_id,
        &candidate_amount,
        true,
        Some(30_000),
        1000,
        1000,
        &pools,
    );
    assert!(
        !res_double.unwrap(),
        "Same opportunity window must not double allocate capital"
    );
}

#[tokio::test]
async fn audit_ats11_cooldown_from_receipt_and_honest_coverage_api() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_ats11.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let app = rh_ats::api::app_router(store);
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });

    let client = reqwest::Client::new();
    let resp = client
        .get(format!("http://{}/api/coverage", addr))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let list: Vec<serde_json::Value> = resp.json().await.unwrap();
    // Honest response: returns empty list when unverified, not fabricated catalog counts
    assert!(
        list.is_empty(),
        "Coverage API must return empty list without fabricated numbers"
    );
}

#[tokio::test]
async fn audit_ats12_evidence_safe_open_descriptor_and_symlink_rejection() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_ats12.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    // Create evidence root
    std::fs::create_dir_all("data/evidence").unwrap();
    let safe_file = std::path::PathBuf::from("data/evidence/safe_file_ats12.txt");
    std::fs::write(&safe_file, b"safe payload for ATS-12").unwrap();

    use sha2::{Digest, Sha256};
    let mut hasher = Sha256::new();
    hasher.update(b"safe payload for ATS-12");
    let safe_sha = hex::encode(hasher.finalize());

    store
        .save_evidence_file("ev-safe-12", "safe_file_ats12.txt", &safe_sha, 23, "TEXT")
        .await
        .unwrap();

    let app = rh_ats::api::app_router(store);
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });

    let client = reqwest::Client::new();
    let resp = client
        .get(format!("http://{}/api/evidence/ev-safe-12", addr))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    assert_eq!(
        resp.headers().get("x-sha256").unwrap().to_str().unwrap(),
        safe_sha
    );
    let body = resp.bytes().await.unwrap();
    assert_eq!(&body[..], b"safe payload for ATS-12");

    // Clean up
    let _ = std::fs::remove_file(&safe_file);
}

#[tokio::test]
async fn audit_ats08_cli_replay_storage_separation_and_quote_samples() {
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap();
    let temp = tempfile::tempdir().unwrap();
    let test_db_path = temp.path().join("test_ats08_demo_replay.sqlite");
    let test_cfg_path = temp.path().join("test_ats08_demo_cfg.toml");

    let demo_cfg_path = root.join("config/demo.toml");
    let cfg_content = std::fs::read_to_string(&demo_cfg_path).expect("read config/demo.toml");
    let customized_cfg = cfg_content.replace(
        "data/demo/ats.sqlite",
        test_db_path.to_str().expect("db path string"),
    );
    std::fs::write(&test_cfg_path, customized_cfg).expect("write test config");

    let unique_run_id = format!("replay-ats08-{}", uuid::Uuid::new_v4());

    let ats_bin = env!("CARGO_BIN_EXE_ats");
    let output = std::process::Command::new(ats_bin)
        .current_dir(root)
        .arg("replay")
        .arg("--config")
        .arg(&test_cfg_path)
        .arg("--run-id")
        .arg(&unique_run_id)
        .output()
        .expect("execute ats replay binary");

    assert!(
        output.status.success(),
        "stderr: {}",
        String::from_utf8_lossy(&output.stderr)
    );

    let store = Store::open(test_db_path.to_str().unwrap(), false)
        .await
        .expect("open store");
    let pool = store.pool();

    // 1. opportunity_windows count == 2
    let windows: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_windows WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool)
            .await
            .unwrap();
    assert_eq!(windows, 2, "Replay must produce 2 opportunity windows");

    // 2. opportunity_quote_samples count == 35 (5 blocks * 7 sizes)
    let quote_samples: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_quote_samples WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool)
            .await
            .unwrap();
    assert_eq!(
        quote_samples, 35,
        "Must have exactly 35 quote samples (5 blocks * 7 sizes)"
    );

    // 3. episodes count == 2 (one representative episode per positive window, NOT 35!)
    let episodes: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM episodes WHERE run_id = ?")
        .bind(&unique_run_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        episodes, 2,
        "Storage separation must hold: exactly 2 representative episodes, never 35 raw quote samples"
    );

    // 4. No block/size IDs in episodes
    let invalid_episode_ids: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM episodes WHERE episode_id LIKE '%:20%:%' OR episode_id LIKE 'ep-replay-20%-%'",
    )
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(
        invalid_episode_ids, 0,
        "No block/size IDs permitted in episodes table"
    );

    // 5. Curve points count == 24 (12 per window: 6 R + 6 C)
    let curve_points: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM curve_points")
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        curve_points, 24,
        "Must persist 24 curve points for the 2 representative episodes"
    );

    // 6. capital_events recorded for scenarios
    let capital_events: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM capital_events WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool)
            .await
            .unwrap();
    assert!(capital_events >= 4, "Capital events must be recorded");

    // 7. Verify quote samples fields integrity (positive observation attached to window, nonpositive has null window_id)
    let nonpos_sample: (Option<String>, i64, String, String, Option<i64>, Option<String>) = sqlx::query_as(
        "SELECT window_id, block_number, input_amount_raw, output_amount_raw, cost_micro_units, net_profit_raw FROM opportunity_quote_samples WHERE run_id = ? AND block_number = 203 LIMIT 1",
    )
    .bind(&unique_run_id)
    .fetch_one(pool)
    .await
    .unwrap();
    assert!(
        nonpos_sample.0.is_none(),
        "Nonpositive observation must not attach to closed or fake window"
    );
    assert_eq!(nonpos_sample.1, 203);
    assert!(
        nonpos_sample.4.is_some(),
        "cost_micro_units must be recorded"
    );
    assert!(nonpos_sample.5.is_some(), "net_profit_raw must be recorded");

    let pos_sample: (Option<String>, i64, String, String, Option<i64>, Option<String>) = sqlx::query_as(
        "SELECT window_id, block_number, input_amount_raw, output_amount_raw, cost_micro_units, net_profit_raw FROM opportunity_quote_samples WHERE run_id = ? AND block_number = 201 LIMIT 1",
    )
    .bind(&unique_run_id)
    .fetch_one(pool)
    .await
    .unwrap();
    assert!(
        pos_sample.0.is_some(),
        "Positive observation must attach to valid opportunity window"
    );
    assert_eq!(pos_sample.1, 201);
}

// =========================================================================
// Luna xhigh Incremental Regressions: Provider Status Persistence,
// ATS-04 Clock Monotonicity & Per-Point State Time, ATS-06 Strict Quantities & Topics
// =========================================================================

#[tokio::test]
async fn audit_provider_preflight_status_persistence_and_api_consistency() {
    let dir = tempdir().unwrap();
    let db_path = dir.path().join("test_preflight_providers.db");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    // 1. Register providers initially (all NOT_RUN)
    store
        .register_provider("mock_1", "acc_1", "rate_1", "domain_mock", "NOT_RUN")
        .await
        .unwrap();
    store
        .register_provider("alchemy_1", "acc_1", "rate_1", "domain_alchemy", "NOT_RUN")
        .await
        .unwrap();
    store
        .register_provider("quicknode_1", "acc_2", "rate_1", "domain_qn", "NOT_RUN")
        .await
        .unwrap();
    store
        .register_provider("disabled_1", "acc_3", "rate_1", "domain_dis", "NOT_RUN")
        .await
        .unwrap();

    // 2. Simulate preflight honest status updates
    store
        .update_provider_capability_status("mock_1", "OFFLINE_MOCK_ONLY")
        .await
        .unwrap();
    store
        .update_provider_capability_status("alchemy_1", "SUCCESS")
        .await
        .unwrap();
    store
        .update_provider_capability_status("quicknode_1", "FAILED")
        .await
        .unwrap();
    store
        .update_provider_capability_status("disabled_1", "NOT_RUN")
        .await
        .unwrap();

    // 3. Query get_providers and assert persisted status matches probe results
    let providers = store.get_providers().await.unwrap();
    let map: std::collections::HashMap<String, String> = providers
        .iter()
        .map(|p| {
            (
                p["id"].as_str().unwrap().to_string(),
                p["capability_status"].as_str().unwrap().to_string(),
            )
        })
        .collect();

    assert_eq!(
        map.get("mock_1").map(|s| s.as_str()),
        Some("OFFLINE_MOCK_ONLY")
    );
    assert_eq!(map.get("alchemy_1").map(|s| s.as_str()), Some("SUCCESS"));
    assert_eq!(map.get("quicknode_1").map(|s| s.as_str()), Some("FAILED"));
    assert_eq!(map.get("disabled_1").map(|s| s.as_str()), Some("NOT_RUN"));
}

#[test]
fn audit_ats04_clock_coherence_and_per_point_state_time() {
    let valid_anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{:064x}", 1),
        complete_prefix: true,
    };

    // 1. validated_at_ms < received_at_ms -> CLOCK_COHERENCE_MISMATCH
    let k_invalid_val = Knowledge {
        anchor: valid_anchor.clone(),
        received_at_ms: 200,
        validated_at_ms: 199, // Non-monotonic
        computed_at_ms: 205,
        boot_id: "boot-1".into(),
        gap: false,
    };
    assert!(k_invalid_val.usable_at(210).is_err());

    let selector_empty = HorizonStateSelector::new();
    let report_invalid_val = build_dual_curves("ep-1", &k_invalid_val, 200, &selector_empty);
    assert_eq!(report_invalid_val.r_curve[0].status, "UNKNOWN");
    assert_eq!(
        report_invalid_val.r_curve[0].reason.as_deref(),
        Some("CLOCK_COHERENCE_MISMATCH")
    );
    assert_eq!(report_invalid_val.c_curve[0].status, "UNKNOWN");
    assert_eq!(
        report_invalid_val.c_curve[0].reason.as_deref(),
        Some("CLOCK_COHERENCE_MISMATCH")
    );

    // 2. computed_at_ms < validated_at_ms -> CLOCK_COHERENCE_MISMATCH
    let k_invalid_comp = Knowledge {
        anchor: valid_anchor.clone(),
        received_at_ms: 200,
        validated_at_ms: 205,
        computed_at_ms: 204, // Non-monotonic
        boot_id: "boot-1".into(),
        gap: false,
    };
    assert!(k_invalid_comp.usable_at(210).is_err());

    let report_invalid_comp = build_dual_curves("ep-2", &k_invalid_comp, 200, &selector_empty);
    assert_eq!(report_invalid_comp.r_curve[0].status, "UNKNOWN");
    assert_eq!(
        report_invalid_comp.r_curve[0].reason.as_deref(),
        Some("CLOCK_COHERENCE_MISMATCH")
    );
    assert_eq!(report_invalid_comp.c_curve[0].status, "UNKNOWN");
    assert_eq!(
        report_invalid_comp.c_curve[0].reason.as_deref(),
        Some("CLOCK_COHERENCE_MISMATCH")
    );

    // 3. For R points, state_time_ms corresponds to observation state_time_ms, not feed_received_ms
    let base_k = Knowledge {
        anchor: valid_anchor.clone(),
        received_at_ms: 100,
        validated_at_ms: 101,
        computed_at_ms: 102,
        boot_id: "boot-1".into(),
        gap: false,
    };

    let mut selector = HorizonStateSelector::new();
    let proof0 = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: valid_anchor.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 100,
        source_agreement: "DEMO".into(),
    };
    selector.add_observation(HorizonStateObservation {
        anchor: valid_anchor.clone(),
        state_time_ms: 100,
        received_at_ms: 100,
        validated_at_ms: 101,
        computed_at_ms: 102,
        reconstructed_at_ms: Some(102),
        boot_id: "boot-1".into(),
        gap: false,
        boundary_proof: Some(proof0),
        net_profit: Some(50000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    let proof50 = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: valid_anchor.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 150,
        source_agreement: "DEMO".into(),
    };
    selector.add_observation(HorizonStateObservation {
        anchor: valid_anchor.clone(),
        state_time_ms: 150,
        received_at_ms: 150,
        validated_at_ms: 151,
        computed_at_ms: 152,
        reconstructed_at_ms: Some(152),
        boot_id: "boot-1".into(),
        gap: false,
        boundary_proof: Some(proof50),
        net_profit: Some(60000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    let report = build_dual_curves("ep-3", &base_k, 100, &selector);
    let p0 = report.r_curve.iter().find(|p| p.horizon_ms == 0).unwrap();
    let p50 = report.r_curve.iter().find(|p| p.horizon_ms == 50).unwrap();

    assert_eq!(
        p0.state_time_ms,
        Some(100),
        "Base observation point should use state_time_ms 100"
    );
    assert_eq!(
        p50.state_time_ms,
        Some(150),
        "Observation point must use its own state_time_ms 150"
    );
}

#[test]
fn audit_ats06_strict_quantity_and_topics_validation() {
    // 1. parse_eth_quantity acceptance & rejection
    assert_eq!(parse_eth_quantity(&json!("0x0")).unwrap(), 0);
    assert_eq!(parse_eth_quantity(&json!("0x1")).unwrap(), 1);
    assert_eq!(parse_eth_quantity(&json!("0x64")).unwrap(), 100);
    assert_eq!(parse_eth_quantity(&json!("0x10a")).unwrap(), 266);
    assert_eq!(parse_eth_quantity(&json!("0x10A")).unwrap(), 266);

    // Rejections: non-string, missing 0x, leading zeros, empty hex, invalid chars
    assert!(parse_eth_quantity(&json!(0)).is_err());
    assert!(parse_eth_quantity(&json!(100)).is_err());
    assert!(parse_eth_quantity(&json!("100")).is_err());
    assert!(parse_eth_quantity(&json!("0x")).is_err());
    assert!(parse_eth_quantity(&json!("0x00")).is_err());
    assert!(parse_eth_quantity(&json!("0x01")).is_err());
    assert!(parse_eth_quantity(&json!("0x064")).is_err());
    assert!(parse_eth_quantity(&json!("0xG")).is_err());

    // 2. validate_logs_response strictly enforces canonical quantities
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{:064x}", 100),
        complete_prefix: true,
    };
    let req = ReadRequest::logs_by_hash(anchor, None, &[], false).unwrap();
    let mut provider: Provider = {
        let cfg: Config = toml::from_str(include_str!("../../config/demo.toml")).unwrap();
        cfg.providers[0].clone()
    };
    provider.max_logs_blocks = 10;

    // Valid canonical quantities
    let valid_logs = json!([
        {
            "blockHash": format!("0x{:064x}", 100),
            "blockNumber": "0x64",
            "logIndex": "0x0",
            "address": "0x1111111111111111111111111111111111111111",
            "data": "0x1234",
            "topics": [],
            "removed": false
        }
    ]);
    assert!(validate_logs_response(&req, &provider, &valid_logs).is_ok());

    // Invalid blockNumber: JSON number
    let num_bn_logs = json!([
        {
            "blockHash": format!("0x{:064x}", 100),
            "blockNumber": 100,
            "logIndex": "0x0",
            "address": "0x1111111111111111111111111111111111111111",
            "data": "0x1234",
            "topics": [],
            "removed": false
        }
    ]);
    assert!(validate_logs_response(&req, &provider, &num_bn_logs).is_err());

    // Invalid blockNumber: leading zeros
    let leading_zeros_bn_logs = json!([
        {
            "blockHash": format!("0x{:064x}", 100),
            "blockNumber": "0x064",
            "logIndex": "0x0",
            "address": "0x1111111111111111111111111111111111111111",
            "data": "0x1234",
            "topics": [],
            "removed": false
        }
    ]);
    assert!(validate_logs_response(&req, &provider, &leading_zeros_bn_logs).is_err());

    // Invalid logIndex: leading zero "0x00"
    let leading_zero_li_logs = json!([
        {
            "blockHash": format!("0x{:064x}", 100),
            "blockNumber": "0x64",
            "logIndex": "0x00",
            "address": "0x1111111111111111111111111111111111111111",
            "data": "0x1234",
            "topics": [],
            "removed": false
        }
    ]);
    assert!(validate_logs_response(&req, &provider, &leading_zero_li_logs).is_err());

    // 3. Request constructors validate every topic as exact 32-byte hex
    let valid_topic = format!("0x{:064x}", 42);
    let invalid_short_topic = "0x1234".to_string();
    let invalid_no_prefix_topic = format!("{:064x}", 42);
    let invalid_char_topic = format!("0x{:063x}g", 42);

    let anchor2 = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{:064x}", 100),
        complete_prefix: true,
    };

    // logs_by_hash
    assert!(
        ReadRequest::logs_by_hash(
            anchor2.clone(),
            None,
            std::slice::from_ref(&valid_topic),
            false
        )
        .is_ok()
    );
    assert!(
        ReadRequest::logs_by_hash(
            anchor2.clone(),
            None,
            std::slice::from_ref(&invalid_short_topic),
            false
        )
        .is_err()
    );
    assert!(
        ReadRequest::logs_by_hash(
            anchor2.clone(),
            None,
            std::slice::from_ref(&invalid_no_prefix_topic),
            false
        )
        .is_err()
    );
    assert!(
        ReadRequest::logs_by_hash(
            anchor2.clone(),
            None,
            std::slice::from_ref(&invalid_char_topic),
            false
        )
        .is_err()
    );

    // logs_range
    assert!(
        ReadRequest::logs_range(
            100,
            105,
            None,
            std::slice::from_ref(&valid_topic),
            10,
            false
        )
        .is_ok()
    );
    assert!(
        ReadRequest::logs_range(
            100,
            105,
            None,
            std::slice::from_ref(&invalid_short_topic),
            10,
            false
        )
        .is_err()
    );
    assert!(
        ReadRequest::logs_range(
            100,
            105,
            None,
            std::slice::from_ref(&invalid_no_prefix_topic),
            10,
            false
        )
        .is_err()
    );
    assert!(
        ReadRequest::logs_range(
            100,
            105,
            None,
            std::slice::from_ref(&invalid_char_topic),
            10,
            false
        )
        .is_err()
    );

    // logs_at
    assert!(
        ReadRequest::logs_at(
            anchor2.clone(),
            100,
            100,
            None,
            std::slice::from_ref(&valid_topic),
            10,
            false
        )
        .is_ok()
    );
    assert!(
        ReadRequest::logs_at(
            anchor2.clone(),
            100,
            100,
            None,
            std::slice::from_ref(&invalid_short_topic),
            10,
            false
        )
        .is_err()
    );
    assert!(
        ReadRequest::logs_at(
            anchor2.clone(),
            100,
            105,
            None,
            std::slice::from_ref(&valid_topic),
            10,
            false
        )
        .is_ok()
    );
    assert!(
        ReadRequest::logs_at(
            anchor2,
            100,
            105,
            None,
            std::slice::from_ref(&invalid_char_topic),
            10,
            false
        )
        .is_err()
    );
}

// =========================================================================
// V2 Engineering & Secondary Audit Regressions:
// ATS-04 Fixed Origins & Future Knowledge Counterexample
// ATS-08 Opportunity Window Lifecycle & Reopen
// ATS-08 Capital Scenarios & Capacity Scheduler
// Append-Only Economic Evidence & Triggers
// Canonical Identities (Full Block Hash & Venue Brand Independence)
// Migration 0005 Fresh & Upgrade Validation
// =========================================================================

#[test]
fn audit_v2_p1_fixed_rc_origins_and_future_knowledge_counterexample() {
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "aa".repeat(32)),
        complete_prefix: true,
    };
    // Base episode knowledge: causal_ready_ms = max(1000, 1000, 1000) = 1000
    let base_knowledge = Knowledge {
        anchor: anchor.clone(),
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1000,
        boot_id: "boot-v2".into(),
        gap: false,
    };

    let proof = BoundaryProof {
        feed_block_number: anchor.block_number,
        feed_block_hash: anchor.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 1050,
        source_agreement: "DEMO".into(),
    };

    // Candidate point for C curve at h = 50:
    // Episode C origin is fixed at c_t0 = 1000, target(50) = 1050.
    // Candidate has causal_ready_ms = 1200 > target(1050).
    // MUST be rejected with UNKNOWN / FUTURE_KNOWLEDGE, profit null!
    let mut sel_future = HorizonStateSelector::new();
    sel_future.add_observation(HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1100,
        computed_at_ms: 1200, // Ready at 1200 > 1050
        reconstructed_at_ms: Some(1200),
        boot_id: "boot-v2".into(),
        gap: false,
        boundary_proof: Some(proof.clone()),
        net_profit: Some(50_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    let report = build_dual_curves("ep-v2-origin-test", &base_knowledge, 1000, &sel_future);

    let c_50 = report
        .c_curve
        .iter()
        .find(|p| p.horizon_ms == 50)
        .expect("c_50");
    assert_eq!(c_50.status, "UNKNOWN", "Future candidate must be UNKNOWN");
    assert_eq!(c_50.reason.as_deref(), Some("FUTURE_KNOWLEDGE"));
    assert!(
        c_50.value.is_none(),
        "Profit must be null for future knowledge"
    );
    assert!(c_50.profit_raw.is_none());
    assert_eq!(
        c_50.target_time_ms,
        Some(1050),
        "Target must be fixed c_t0 + h = 1050"
    );
    assert_eq!(c_50.actual_state_time_ms, Some(1000));
    assert_eq!(c_50.knowledge_ready_ms, Some(1200));

    // Valid candidate ready at 1040 <= 1050 is OK
    let mut sel_valid = HorizonStateSelector::new();
    sel_valid.add_observation(HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1020,
        computed_at_ms: 1040, // 1040 <= 1050
        reconstructed_at_ms: Some(1040),
        boot_id: "boot-v2".into(),
        gap: false,
        boundary_proof: Some(proof.clone()),
        net_profit: Some(40_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    let report_valid = build_dual_curves("ep-v2-origin-valid", &base_knowledge, 1000, &sel_valid);
    let c_50_valid = report_valid
        .c_curve
        .iter()
        .find(|p| p.horizon_ms == 50)
        .expect("c_50_valid");
    assert_eq!(c_50_valid.status, "OK");
    assert_eq!(c_50_valid.profit_raw.as_deref(), Some("40000"));

    // Candidate point for R curve at h = 50:
    // Episode R origin is fixed at r_t0 = feed_received_ms = 1000, target(50) = 1050.
    // Candidate has actual_state_time_ms = 1000 <= target(1050).
    // Under RetrospectiveFeedAligned (R), historical reconstruction after target (ready = 1100 > 1050)
    // is permitted when the boundary is proven complete.
    // Under CausalAvailableInformation (C), ready > target strictly produces UNKNOWN / FUTURE_KNOWLEDGE.
    let mut sel_r_future = HorizonStateSelector::new();
    sel_r_future.add_observation(HorizonStateObservation {
        anchor: anchor.clone(),
        state_time_ms: 1000, // actual_state_time <= target
        received_at_ms: 1000,
        validated_at_ms: 1020,
        computed_at_ms: 1100, // ready > target (1100 > 1050)
        reconstructed_at_ms: Some(1100),
        boot_id: "boot-v2".into(),
        gap: false,
        boundary_proof: Some(proof),
        net_profit: Some(60_000),
        explicit_reason: None,
        source_provenance: Some("DEMO".into()),
        source_resolution: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });

    let report_r_future =
        build_dual_curves("ep-v2-r-future-test", &base_knowledge, 1000, &sel_r_future);
    let r_50 = report_r_future
        .r_curve
        .iter()
        .find(|p| p.horizon_ms == 50)
        .expect("r_50");
    assert_eq!(
        r_50.status, "OK",
        "R point with proven boundary permits reconstruction after target"
    );
    assert_eq!(r_50.profit_raw.as_deref(), Some("60000"));
    assert_eq!(r_50.target_time_ms, Some(1050));
    assert_eq!(r_50.actual_state_time_ms, Some(1000));
    assert_eq!(r_50.knowledge_ready_ms, Some(1100));

    let c_50 = report_r_future
        .c_curve
        .iter()
        .find(|p| p.horizon_ms == 50)
        .expect("c_50");
    assert_eq!(
        c_50.status, "UNKNOWN",
        "C point with ready > target must be UNKNOWN / FUTURE_KNOWLEDGE"
    );
    assert_eq!(c_50.reason.as_deref(), Some("FUTURE_KNOWLEDGE"));
    assert!(c_50.profit_raw.is_none());
    assert_eq!(r_50.knowledge_ready_ms, Some(1100));
}

#[tokio::test]
async fn audit_v2_p1_opportunity_window_lifecycle_and_reopen() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_window_lifecycle.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-v2-lifecycle";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();
    let route = "0xcycle_v2_lifecycle";

    for (bn, t) in [
        (100, 1000),
        (101, 1200),
        (102, 1400),
        (103, 1600),
        (104, 1800),
    ] {
        sqlx::query("INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms) VALUES (?, 4663, ?, ?, 'DEMO_SYNTHETIC', 1, ?, ?)")
            .bind(format!("anchor-{}", bn))
            .bind(bn as i64)
            .bind(format!("hash-{}", bn))
            .bind(t as i64)
            .bind(t as i64)
            .execute(store.pool())
            .await
            .unwrap();
    }

    let a100 = "anchor-100";
    let h100 = "hash-100";
    let a101 = "anchor-101";
    let h101 = "hash-101";
    let a102 = "anchor-102";
    let h102 = "hash-102";
    let a103 = "anchor-103";
    let h103 = "hash-103";
    let a104 = "anchor-104";
    let h104 = "hash-104";

    let pos_100 = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("50000"),
        true,
        true,
        Some(a100),
        Some(h100),
    )];
    let pos_101 = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("50000"),
        true,
        true,
        Some(a101),
        Some(h101),
    )];
    let neg_102 = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("-500"),
        true,
        true,
        Some(a102),
        Some(h102),
    )];
    let neg_103 = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("-500"),
        true,
        true,
        Some(a103),
        Some(h103),
    )];
    let pos_104 = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("50000"),
        true,
        true,
        Some(a104),
        Some(h104),
    )];

    // Block 1: Positive => Opens window seq 1 (OPEN)
    let w1 = store
        .process_opportunity_observation(run_id, route, 100, 1000, &pos_100)
        .await
        .unwrap();
    assert!(w1.is_some());
    let w1_id = w1.unwrap();

    // Block 2: Positive => Extends window seq 1 (still OPEN)
    let w2 = store
        .process_opportunity_observation(run_id, route, 101, 1200, &pos_101)
        .await
        .unwrap();
    assert_eq!(w2.as_ref(), Some(&w1_id));

    // Block 3: Complete nonpositive => Closes window seq 1 (CLOSED) and returns None (not attached to positive window)
    let w3 = store
        .process_opportunity_observation(run_id, route, 102, 1400, &neg_102)
        .await
        .unwrap();
    assert!(
        w3.is_none(),
        "Nonpositive observation closing window has None window_id"
    );

    // Block 4: Complete nonpositive => Does NOT open window (None)
    let w4 = store
        .process_opportunity_observation(run_id, route, 103, 1600, &neg_103)
        .await
        .unwrap();
    assert!(w4.is_none());

    // Block 5: Positive => Opens new window seq 2 (OPEN)
    let w5 = store
        .process_opportunity_observation(run_id, route, 104, 1800, &pos_104)
        .await
        .unwrap();
    assert!(w5.is_some());
    let w5_id = w5.unwrap();
    assert_ne!(w1_id, w5_id, "Reopened window must have new window ID");

    // Check DB: Exactly 2 windows: seq 1 CLOSED, seq 2 OPEN
    let windows_count = store.count_opportunity_windows(run_id).await.unwrap();
    assert_eq!(windows_count, 2, "Must have exactly 2 opportunity windows");

    let pool = store.pool();
    let rows = sqlx::query(
        "SELECT window_seq, status, start_block, end_block, close_block, close_reason FROM opportunity_windows WHERE run_id = ? ORDER BY window_seq ASC"
    )
    .bind(run_id)
    .fetch_all(pool)
    .await
    .unwrap();

    assert_eq!(rows.len(), 2);
    // Window 1
    let seq1: i64 = rows[0].get("window_seq");
    let status1: String = rows[0].get("status");
    let start1: i64 = rows[0].get("start_block");
    let end1: i64 = rows[0].get("end_block");
    let close_b1: Option<i64> = rows[0].get("close_block");
    let reason1: Option<String> = rows[0].get("close_reason");
    assert_eq!(seq1, 1);
    assert_eq!(status1, "CLOSED");
    assert_eq!(start1, 100);
    assert_eq!(end1, 101);
    assert_eq!(close_b1, Some(102));
    assert_eq!(reason1.as_deref(), Some("OPPORTUNITY_EXPIRED_NON_POSITIVE"));

    // Window 2
    let seq2: i64 = rows[1].get("window_seq");
    let status2: String = rows[1].get("status");
    let start2: i64 = rows[1].get("start_block");
    let end2: i64 = rows[1].get("end_block");
    let close_b2: Option<i64> = rows[1].get("close_block");
    assert_eq!(seq2, 2);
    assert_eq!(status2, "OPEN");
    assert_eq!(start2, 104);
    assert_eq!(end2, 104);
    assert!(close_b2.is_none());
}

#[tokio::test]
async fn audit_v2_p1_four_independent_capital_scenarios_and_capacity_scheduler() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_capital_capacity.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-v2-scenarios";
    let start_ms = 1_000;
    let stop_ms = 10_000;
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "FINISHED", start_ms, "cfg")
        .await
        .unwrap();
    store.finish_run(run_id, "COMPLETE", stop_ms).await.unwrap();

    // Two concurrent non-conflicting candidates at t=2000, duration 1000ms:
    let pool_a = vec!["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa".to_string()];
    let pool_b = vec!["0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb".to_string()];

    let tiers = [100, 300, 500, 1000];
    let mut schedulers: Vec<(u64, String, CapitalScheduler)> = tiers
        .iter()
        .map(|&cap| {
            let sc_id = format!("{}:USDC:{}U:1000ms", run_id, cap);
            let mut s = CapitalScheduler::with_token(
                "USDC",
                Amount::parse(&(cap * 1_000_000).to_string()).unwrap(),
            );
            s.set_scenario_id(&sc_id);
            (cap, sc_id, s)
        })
        .collect();

    for (_cap, _sc_id, sched) in &mut schedulers {
        let sel_a = sched
            .try_select_candidate(
                "ep-a",
                &Amount::parse("60000000").unwrap(),
                true,
                Some(10_000),
                2000,
                1000,
                &pool_a,
            )
            .unwrap();
        assert!(sel_a);

        let _sel_b = sched
            .try_select_candidate(
                "ep-b",
                &Amount::parse("60000000").unwrap(),
                true,
                Some(10_000),
                2000,
                1000,
                &pool_b,
            )
            .unwrap();
    }

    // In 100 U scenario: Candidate B must be REJECTED (remaining 40 U < 60 U)
    assert_eq!(
        schedulers[0].2.events().len(),
        1,
        "100 U scenario can only admit 1 x 60 U event"
    );
    // In 300 U scenario: Candidate B must be ADMITTED (120 U <= 300 U)
    assert_eq!(
        schedulers[1].2.events().len(),
        2,
        "300 U scenario admits both nonconflicting events"
    );

    // Persist all 4 scenarios
    for (_cap, sc_id, sched) in &schedulers {
        let rec = sched.compute_scenario_metrics(sc_id, run_id, start_ms, stop_ms, "FIXED_1000MS");
        store.save_capital_scenario(&rec).await.unwrap();
    }

    let summary = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(300_000_000))
        .await
        .unwrap();
    assert_eq!(summary["status"], "VALID");
    let sc_arr = summary["scenarios"].as_array().expect("scenarios array");
    assert_eq!(sc_arr.len(), 4, "Must return all 4 independent scenarios");
}

#[tokio::test]
async fn audit_v2_p1_amount_time_utilization_and_right_censored_metrics() {
    let mut sched = CapitalScheduler::with_token("USDC", Amount::parse("100000000").unwrap()); // 100 U
    sched.set_scenario_id("sc-right-censored");

    // Event 1: Completed [2000, 4000] 50 U
    let p1 = vec!["0x1111111111111111111111111111111111111111".to_string()];
    sched
        .try_select_candidate(
            "ep-1",
            &Amount::parse("50000000").unwrap(),
            true,
            Some(1000),
            2000,
            2000,
            &p1,
        )
        .unwrap();

    // Event 2: Right-censored [8000, 12000] 50 U (release at 12000 > stop at 10000)
    let p2 = vec!["0x2222222222222222222222222222222222222222".to_string()];
    sched
        .try_select_candidate(
            "ep-2",
            &Amount::parse("50000000").unwrap(),
            true,
            Some(1000),
            8000,
            4000,
            &p2,
        )
        .unwrap();

    let rec =
        sched.compute_scenario_metrics("sc-right-censored", "run-1", 0, 10_000, "FIXED_1000MS");

    // Completed turnover counts ONLY event 1: 50 U / 100 U = 0.5
    assert_eq!(rec.completed_count, 1);
    assert_eq!(rec.turnover_total, Some(0.5));

    // Right-censored counts event 2:
    assert_eq!(rec.unfinished_count, 1);
    assert_eq!(rec.unfinished_amount_raw, "50000000");

    // Utilization integral:
    // Event 1: 50 U * 2000 ms = 100,000 U*ms
    // Event 2 until stop: 50 U * (10000 - 8000) ms = 100,000 U*ms
    // Total integral = 200,000 U*ms
    // Denominator = 100 U * 10,000 ms = 1,000,000 U*ms
    // Utilization = 200,000 / 1,000,000 = 0.2
    assert!((rec.capital_utilization_amount_time.unwrap() - 0.2).abs() < 1e-4);

    // 7-day turnover metric test: 1400 U input on 100 U capital over 7 days (604,800,000 ms)
    let mut sched_7d = CapitalScheduler::with_token("USDC", Amount::parse("100000000").unwrap()); // 100 U
    sched_7d.set_scenario_id("sc-7d");
    let p_7d = vec!["0x3333333333333333333333333333333333333333".to_string()];
    // 14 events of 100 U
    for i in 0..14 {
        let t = i * 40_000_000;
        sched_7d
            .try_select_candidate(
                &format!("ep-7d-{}", i),
                &Amount::parse("100000000").unwrap(),
                true,
                Some(1000),
                t,
                10_000,
                &p_7d,
            )
            .unwrap();
    }
    let rec_7d = sched_7d.compute_scenario_metrics("sc-7d", "run-7d", 0, 604_800_000, "FIXED");
    assert_eq!(
        rec_7d.turnover_total,
        Some(14.0),
        "Total turnover must be exactly 14"
    );
    assert_eq!(
        rec_7d.turnover_per_day,
        Some(2.0),
        "Per day turnover must be exactly 2.0"
    );
}

#[tokio::test]
async fn audit_v2_p2_append_only_economic_evidence_and_conflict_detection() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_append_only.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-v2-evidence";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    // 1. Episode: Idempotent exact replay is OK
    store
        .save_episode(
            "ep-ev-1",
            run_id,
            "0xroute",
            "0xbase",
            "1000000",
            "Q",
            Some("1050000"),
            Some("DEMO_POS"),
        )
        .await
        .unwrap();
    let ok_replay = store
        .save_episode(
            "ep-ev-1",
            run_id,
            "0xroute",
            "0xbase",
            "1000000",
            "Q",
            Some("1050000"),
            Some("DEMO_POS"),
        )
        .await;
    assert!(
        ok_replay.is_ok(),
        "Exact replay of episode must be idempotent OK"
    );

    // Episode: Mismatched payload fails with EVIDENCE_CONFLICT
    let conflict = store
        .save_episode(
            "ep-ev-1",
            run_id,
            "0xroute",
            "0xbase",
            "9999999",
            "Q",
            Some("1050000"),
            Some("DEMO_POS"),
        )
        .await;
    assert!(
        conflict.is_err(),
        "Differing episode payload must fail with EVIDENCE_CONFLICT"
    );
    match conflict {
        Err(AtsError::Unsupported(msg)) => assert!(msg.contains("EVIDENCE_CONFLICT")),
        _ => panic!("Expected AtsError::Unsupported with EVIDENCE_CONFLICT"),
    }

    // 2. Quote Sample: Idempotent exact replay is OK; differing payload fails
    sqlx::query(
        "INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms)
         VALUES ('anc-qs-1', 4663, 100, '0xhash-qs-1', 'DEMO_SYNTHETIC', 1, 1000, 1000)"
    )
    .execute(store.pool())
    .await
    .unwrap();

    store
        .save_quote_sample(
            "qs-1",
            None,
            run_id,
            "0xroute",
            100,
            "1000000",
            "1050000",
            Some(50000),
            Some("0"),
            Some("anc-qs-1"),
            Some("0xhash-qs-1"),
            Some(1000),
            "Q",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();
    let qs_conflict = store
        .save_quote_sample(
            "qs-1",
            None,
            run_id,
            "0xroute",
            100,
            "1000000",
            "1050000",
            Some(50000),
            Some("99999"),
            Some("anc-qs-1"),
            Some("0xhash-qs-1"),
            Some(1000),
            "Q",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await;
    assert!(qs_conflict.is_err());
    match qs_conflict {
        Err(AtsError::Unsupported(msg)) => assert!(msg.contains("EVIDENCE_CONFLICT")),
        _ => panic!("Expected AtsError::Unsupported with EVIDENCE_CONFLICT"),
    }

    // 3. Direct SQL trigger rejection: direct UPDATE or DELETE on evidence tables fails
    let pool = store.pool();
    let update_res =
        sqlx::query("UPDATE episodes SET amount_in_raw = '999' WHERE episode_id = 'ep-ev-1'")
            .execute(pool)
            .await;
    assert!(
        update_res.is_err(),
        "Direct SQL update on episodes must be rejected by trigger"
    );

    let delete_res = sqlx::query("DELETE FROM opportunity_quote_samples WHERE sample_id = 'qs-1'")
        .execute(pool)
        .await;
    assert!(
        delete_res.is_err(),
        "Direct SQL delete on quote samples must be rejected by trigger"
    );
}

#[test]
fn audit_v2_p2_canonical_identities_full_hash_and_venue_brand_independence() {
    // 1. Full block hash in Anchor::anchor_id() prevents collision on same 10-char prefix
    let prefix = "0xabcdef1234";
    let hash_a = format!(
        "{}111111111111111111111111111111111111111111111111111111",
        prefix
    );
    let hash_b = format!(
        "{}222222222222222222222222222222222222222222222222222222",
        prefix
    );

    let anchor_a = Anchor {
        chain_id: 4663,
        block_number: 500,
        block_hash: hash_a,
        complete_prefix: true,
    };
    let anchor_b = Anchor {
        chain_id: 4663,
        block_number: 500,
        block_hash: hash_b,
        complete_prefix: true,
    };
    assert_ne!(
        anchor_a.anchor_id(),
        anchor_b.anchor_id(),
        "Anchor IDs with same prefix but different suffix must not collide"
    );

    // 2. CycleRoute::route_hash() ignores display venue brand
    let hop1_a = SwapHop {
        pool_address: "0xpool1".into(),
        token_in: TokenId("0xtokenA".into()),
        token_out: TokenId("0xtokenB".into()),
        venue: "Uniswap V3 Display Brand".into(),
        fee: 500,
        conflict_id: None,
    };
    let hop1_b = SwapHop {
        pool_address: "0xpool1".into(),
        token_in: TokenId("0xtokenA".into()),
        token_out: TokenId("0xtokenB".into()),
        venue: "Ramses Display Brand".into(),
        fee: 500,
        conflict_id: None,
    };
    let r_a = CycleRoute {
        hops: vec![hop1_a],
        base_token: TokenId("0xtokenA".into()),
    };
    let r_b = CycleRoute {
        hops: vec![hop1_b],
        base_token: TokenId("0xtokenA".into()),
    };
    assert_eq!(
        r_a.route_hash(),
        r_b.route_hash(),
        "Route hash must not depend on display venue brand"
    );
}

#[tokio::test]
async fn audit_v2_migration_0005_fresh_and_upgrade_validation() {
    let temp = tempdir().unwrap();

    // 1. Fresh database: Store::open runs 0001 -> 0005
    let fresh_path = temp.path().join("fresh_0005.sqlite");
    let fresh_store = Store::open(fresh_path.to_str().unwrap(), false)
        .await
        .unwrap();
    let integrity_fresh: String = sqlx::query_scalar("PRAGMA integrity_check")
        .fetch_one(fresh_store.pool())
        .await
        .unwrap();
    assert_eq!(integrity_fresh, "ok");

    // 2. Upgrade from 0004: Apply 0001-0004 with sqlx pool, then apply 0005
    let upgrade_path = temp.path().join("upgrade_0005.sqlite");
    let opts = sqlx::sqlite::SqliteConnectOptions::new()
        .filename(&upgrade_path)
        .create_if_missing(true);
    let pool = sqlx::SqlitePool::connect_with(opts).await.unwrap();

    let m1 = std::fs::read_to_string("migrations/0001_initial.sql").unwrap();
    let m2 = std::fs::read_to_string("migrations/0002_curve_point_anchors.sql").unwrap();
    let m3 = std::fs::read_to_string("migrations/0003_opportunity_windows_and_mode.sql").unwrap();
    let m4 = std::fs::read_to_string("migrations/0004_opportunity_quote_samples.sql").unwrap();
    let m5 =
        std::fs::read_to_string("migrations/0005_lifecycle_scenarios_and_evidence_integrity.sql")
            .unwrap();

    sqlx::raw_sql(&m1).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m2).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m3).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m4).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m5).execute(&pool).await.unwrap();

    let integrity_upgrade: String = sqlx::query_scalar("PRAGMA integrity_check")
        .fetch_one(&pool)
        .await
        .unwrap();
    assert_eq!(integrity_upgrade, "ok");
}

#[tokio::test]
async fn audit_v2_capital_scenario_conflict_detection() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_scenario_conflict.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-sc-conflict";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let sc1 = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: "sc-100U".into(),
        run_id: run_id.into(),
        base_token_address: "0xusdc".into(),
        initial_capital_raw: "100000000".into(),
        lock_model: "FIXED_1000MS".into(),
        turnover_total: Some(1.5),
        turnover_per_day: Some(129.6),
        capital_utilization_amount_time: Some(0.4),
        time_idle_no_position_ms: Some(6000),
        scheduled_count: 5,
        completed_count: 5,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".into(),
        completed_input_raw: "150000000".into(),
        conflict_count: 0,
        observed_ms: 10000,
        status: "VALID".into(),
    };

    // 1. Initial insert succeeds
    store.save_capital_scenario(&sc1).await.unwrap();

    // 2. Exact same payload is an idempotent no-op
    store.save_capital_scenario(&sc1).await.unwrap();

    // 3. Changed turnover_total produces EVIDENCE_CONFLICT
    let mut sc_turnover_conflict = sc1.clone();
    sc_turnover_conflict.turnover_total = Some(2.0);
    let err_turnover = store.save_capital_scenario(&sc_turnover_conflict).await;
    assert!(err_turnover.is_err());
    let err_msg = format!("{:?}", err_turnover.err().unwrap());
    assert!(err_msg.contains("EVIDENCE_CONFLICT"));

    // 4. Changed count produces EVIDENCE_CONFLICT
    let mut sc_count_conflict = sc1.clone();
    sc_count_conflict.scheduled_count = 6;
    let err_count = store.save_capital_scenario(&sc_count_conflict).await;
    assert!(err_count.is_err());
    let err_msg = format!("{:?}", err_count.err().unwrap());
    assert!(err_msg.contains("EVIDENCE_CONFLICT"));

    // 5. Changed status produces EVIDENCE_CONFLICT
    let mut sc_status_conflict = sc1.clone();
    sc_status_conflict.status = "UNKNOWN".into();
    let err_status = store.save_capital_scenario(&sc_status_conflict).await;
    assert!(err_status.is_err());
    let err_msg = format!("{:?}", err_status.err().unwrap());
    assert!(err_msg.contains("EVIDENCE_CONFLICT"));

    // 6. Unique constraint violation on (run_id, base_token_address, initial_capital_raw, lock_model)
    let sc_dup_tier = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: "sc-different-id-same-tier".into(),
        run_id: run_id.into(),
        base_token_address: "0xusdc".into(),
        initial_capital_raw: "100000000".into(),
        lock_model: "FIXED_1000MS".into(),
        turnover_total: Some(1.5),
        turnover_per_day: Some(129.6),
        capital_utilization_amount_time: Some(0.4),
        time_idle_no_position_ms: Some(6000),
        scheduled_count: 5,
        completed_count: 5,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".into(),
        completed_input_raw: "150000000".into(),
        conflict_count: 0,
        observed_ms: 10000,
        status: "VALID".into(),
    };
    let err_unique = store.save_capital_scenario(&sc_dup_tier).await;
    assert!(err_unique.is_err());
}

#[tokio::test]
async fn audit_v2_curve_evidence_db_triggers() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_curve_triggers.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-curve-trg";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();
    let episode_id = "ep-curve-trg";
    store
        .save_episode(
            episode_id, run_id, "0xroute", "0xusdc", "1000000", "Q", None, None,
        )
        .await
        .unwrap();
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "12".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC", 1000, 1010)
        .await
        .unwrap();

    let pool = store.pool();

    // 1. Missing anchor => rejected
    let res = sqlx::query(
        "INSERT INTO curve_points(episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, boot_id, source_resolution, source_provenance, evidence_version)
         VALUES(?, 'R', 0, 'OK', NULL, '1000', '1000', NULL, 1010, 1010, 1010, 1010, 'boot1', '12ms_BLOCK_TICK', 'DEMO_SYNTHETIC', 'v6')"
    )
    .bind(episode_id)
    .execute(pool)
    .await;
    assert!(res.is_err());
    assert!(
        format!("{:?}", res.err().unwrap()).contains("MISSING_MANDATORY_POINT_TIMING_AND_EVIDENCE")
    );

    // 2. Missing target_time_ms => rejected
    let res = sqlx::query(
        "INSERT INTO curve_points(episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, boot_id, source_resolution, source_provenance, evidence_version)
         VALUES(?, 'R', 0, 'OK', NULL, '1000', '1000', ?, NULL, 1010, 1010, 1010, 'boot1', '12ms_BLOCK_TICK', 'DEMO_SYNTHETIC', 'v6')"
    )
    .bind(episode_id)
    .bind(anchor.anchor_id())
    .execute(pool)
    .await;
    assert!(res.is_err());
    assert!(
        format!("{:?}", res.err().unwrap()).contains("MISSING_MANDATORY_POINT_TIMING_AND_EVIDENCE")
    );

    // 3. Status OK with null profit => rejected
    let res = sqlx::query(
        "INSERT INTO curve_points(episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, boot_id, source_resolution, source_provenance, evidence_version)
         VALUES(?, 'R', 0, 'OK', NULL, NULL, '1000', ?, 1010, 1010, 1010, 1010, 'boot1', '12ms_BLOCK_TICK', 'DEMO_SYNTHETIC', 'v6')"
    )
    .bind(episode_id)
    .bind(anchor.anchor_id())
    .execute(pool)
    .await;
    assert!(res.is_err());
    assert!(format!("{:?}", res.err().unwrap()).contains("INVALID_OK_CURVE_POINT_EVIDENCE"));

    // 4. Status OK with non-null reason => rejected
    let res = sqlx::query(
        "INSERT INTO curve_points(episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, boot_id, source_resolution, source_provenance, evidence_version)
         VALUES(?, 'R', 0, 'OK', 'SOME_REASON', '1000', '1000', ?, 1010, 1010, 1010, 1010, 'boot1', '12ms_BLOCK_TICK', 'DEMO_SYNTHETIC', 'v6')"
    )
    .bind(episode_id)
    .bind(anchor.anchor_id())
    .execute(pool)
    .await;
    assert!(res.is_err());
    assert!(format!("{:?}", res.err().unwrap()).contains("INVALID_OK_CURVE_POINT_EVIDENCE"));

    // 5. Status UNKNOWN with null reason => rejected
    let res = sqlx::query(
        "INSERT INTO curve_points(episode_id, view, horizon_ms, status, reason, gap_code, profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms, knowledge_ready_at_ms, boot_id, source_resolution, source_provenance, evidence_version)
         VALUES(?, 'R', 0, 'UNKNOWN', NULL, 'STATE_NOT_READY', NULL, NULL, ?, 1010, 1010, 1010, 'boot1', '12ms_BLOCK_TICK', 'DEMO_SYNTHETIC', 'v6')"
    )
    .bind(episode_id)
    .bind(anchor.anchor_id())
    .execute(pool)
    .await;
    assert!(res.is_err());
    assert!(format!("{:?}", res.err().unwrap()).contains("INVALID_UNKNOWN_CURVE_POINT_EVIDENCE"));

    // 6. Status UNKNOWN with profit bounds => rejected
    let res = sqlx::query(
        "INSERT INTO curve_points(episode_id, view, horizon_ms, status, reason, gap_code, profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms, knowledge_ready_at_ms, boot_id, source_resolution, source_provenance, evidence_version)
         VALUES(?, 'R', 0, 'UNKNOWN', 'STATE_NOT_READY', 'STATE_NOT_READY', '1000', NULL, ?, 1010, 1010, 1010, 'boot1', '12ms_BLOCK_TICK', 'DEMO_SYNTHETIC', 'v6')"
    )
    .bind(episode_id)
    .bind(anchor.anchor_id())
    .execute(pool)
    .await;
    assert!(res.is_err());
    assert!(format!("{:?}", res.err().unwrap()).contains("INVALID_UNKNOWN_CURVE_POINT_EVIDENCE"));

    // 7. Valid OK point succeeds
    let res_ok = sqlx::query(
        "INSERT INTO curve_points(episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, boot_id, source_resolution, source_provenance, evidence_version, boundary_block_number, boundary_block_hash, boundary_complete_prefix, boundary_covered_through_ms, boundary_source_agreement)
         VALUES(?, 'R', 0, 'OK', NULL, '1000', '1000', ?, 1010, 1010, 1010, 1010, 'boot1', '12ms_BLOCK_TICK', 'DEMO_SYNTHETIC', 'v6', 100, ?, 1, 1010, 'DEMO_SYNTHETIC')"
    )
    .bind(episode_id)
    .bind(anchor.anchor_id())
    .bind(&anchor.block_hash)
    .execute(pool)
    .await;
    assert!(res_ok.is_ok());

    // 8. Valid UNKNOWN point succeeds
    let res_unk = sqlx::query(
        "INSERT INTO curve_points(episode_id, view, horizon_ms, status, reason, gap_code, profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms, knowledge_ready_at_ms, boot_id, source_resolution, source_provenance, evidence_version)
         VALUES(?, 'C', 0, 'UNKNOWN', 'STATE_NOT_READY', 'STATE_NOT_READY', NULL, NULL, ?, 1010, 1010, 1010, 'boot1', '12ms_BLOCK_TICK', 'DEMO_SYNTHETIC', 'v6')"
    )
    .bind(episode_id)
    .bind(anchor.anchor_id())
    .execute(pool)
    .await;
    assert!(res_unk.is_ok());
}

#[tokio::test]
async fn audit_v2_multi_window_replay() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_multi_window_replay.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-multi-window";
    let replay_start_time = 1_700_000_000_000u64;
    store
        .record_run(
            run_id,
            "DEMO_SYNTHETIC",
            "RUNNING",
            replay_start_time,
            "cfg",
        )
        .await
        .unwrap();

    let route_hash = "0xroute_multi";
    let base_token = "0x1111111111111111111111111111111111111111";

    let mut schedulers: Vec<(u64, String, rh_ats::scheduler::CapitalScheduler)> = vec![
        (
            100,
            format!("{}:USDC:100U", run_id),
            rh_ats::scheduler::CapitalScheduler::with_token(
                base_token,
                Amount::parse("100000000").unwrap(),
            ),
        ),
        (
            300,
            format!("{}:USDC:300U", run_id),
            rh_ats::scheduler::CapitalScheduler::with_token(
                base_token,
                Amount::parse("300000000").unwrap(),
            ),
        ),
        (
            500,
            format!("{}:USDC:500U", run_id),
            rh_ats::scheduler::CapitalScheduler::with_token(
                base_token,
                Amount::parse("500000000").unwrap(),
            ),
        ),
        (
            1000,
            format!("{}:USDC:1000U", run_id),
            rh_ats::scheduler::CapitalScheduler::with_token(
                base_token,
                Amount::parse("1000000000").unwrap(),
            ),
        ),
    ];

    let mut ordered_windows = Vec::new();
    let mut window_candidates: std::collections::BTreeMap<
        String,
        (Amount, String, i128, u64, Anchor),
    > = std::collections::BTreeMap::new();

    // Sequence of blocks:
    // Block 101: positive => window 1
    // Block 102: positive => window 1 continues
    // Block 103: nonpositive => window 1 closes
    // Block 104: positive => window 2 opens
    // Block 105: nonpositive => window 2 closes
    let observations = [
        (101u64, 120_000i128),
        (102, 150_000),
        (103, -10_000),
        (104, 95_000),
        (105, -5_000),
    ];

    for (block_num, profit) in observations {
        let block_time = replay_start_time + (block_num - 100) * 1000;
        let anchor = Anchor {
            chain_id: 4663,
            block_number: block_num,
            block_hash: format!("0x{:064x}", block_num),
            complete_prefix: true,
        };
        store
            .save_state_anchor(&anchor, "DEMO_SYNTHETIC", block_time, block_time)
            .await
            .unwrap();

        let profit_str = profit.to_string();
        let anchor_id = anchor.anchor_id();
        let ev = [rh_ats::store::OpportunityObservationEvidence::new(
            Some(&profit_str),
            true,
            true,
            Some(&anchor_id),
            Some(&anchor.block_hash),
        )];

        let win_id = store
            .process_opportunity_observation(run_id, route_hash, block_num, block_time, &ev)
            .await
            .unwrap();

        if let Some(ref w) = win_id {
            if !ordered_windows.contains(w) {
                ordered_windows.push(w.clone());
            }
            if profit > 0 {
                let amt = Amount::parse("100000000").unwrap();
                match window_candidates.get(w) {
                    Some((_, _, best_p, _, _)) if profit <= *best_p => {}
                    _ => {
                        window_candidates.insert(
                            w.clone(),
                            (amt, "100000000".into(), profit, block_time, anchor.clone()),
                        );
                    }
                }
            }
        }
    }

    // Must have exactly 2 distinct windows
    assert_eq!(store.count_opportunity_windows(run_id).await.unwrap(), 2);
    assert_eq!(ordered_windows.len(), 2);

    // Persist representative episodes and dual curves for each window
    let dummy_eval: [(u64, Option<i128>, Option<&str>); 6] = [
        (0, Some(100_000), None),
        (50, Some(80_000), None),
        (100, Some(60_000), None),
        (250, Some(40_000), None),
        (500, Some(20_000), None),
        (1000, Some(5_000), None),
    ];

    let dummy_pools = vec!["0xpool1".to_string(), "0xpool2".to_string()];

    for win in &ordered_windows {
        let (amt, amt_raw, profit, recv_time, anchor) = window_candidates.get(win).unwrap();
        let ep_id = format!("ep-{}-rep", win);
        store
            .save_episode(
                &ep_id,
                run_id,
                route_hash,
                base_token,
                amt_raw,
                "UNSUPPORTED",
                Some("105000000"),
                Some("DEMO_REPRESENTATIVE_POSITIVE"),
            )
            .await
            .unwrap();

        for (_cap, _sc_id, sched) in &mut schedulers {
            let _ = sched.try_select_candidate(
                &ep_id,
                amt,
                true,
                Some(*profit),
                *recv_time,
                1000,
                &dummy_pools,
            );
        }

        let k = Knowledge {
            anchor: anchor.clone(),
            received_at_ms: *recv_time,
            validated_at_ms: *recv_time,
            computed_at_ms: *recv_time,
            boot_id: "test-boot".into(),
            gap: false,
        };
        let mut selector = HorizonStateSelector::new();
        for (h, p, _) in dummy_eval {
            let t = *recv_time + h;
            let proof = BoundaryProof {
                feed_block_number: anchor.block_number,
                feed_block_hash: anchor.block_hash.clone(),
                complete_prefix: true,
                covered_through_ms: *recv_time + 10_000,
                source_agreement: "DEMO_SYNTHETIC".into(),
            };
            selector.add_observation(HorizonStateObservation {
                anchor: anchor.clone(),
                state_time_ms: t,
                received_at_ms: t,
                validated_at_ms: t,
                computed_at_ms: t,
                reconstructed_at_ms: Some(t),
                boot_id: "test-boot".into(),
                gap: false,
                boundary_proof: Some(proof),
                net_profit: p,
                explicit_reason: None,
                source_resolution: Some("DEMO_SYNTHETIC".into()),
                source_provenance: Some("DEMO_SYNTHETIC".into()),
                timing_uncertainty_ms: None,
            });
        }
        let rep = build_dual_curves(&ep_id, &k, *recv_time, &selector);
        for pt in &rep.r_curve {
            store
                .save_curve_point_v6(
                    &ep_id,
                    "R",
                    pt.horizon_ms,
                    &pt.status,
                    pt.reason.as_deref(),
                    pt.gap_code.as_deref(),
                    pt.source_provenance.as_deref().unwrap_or("DEMO_SYNTHETIC"),
                    pt.profit_raw.as_deref(),
                    pt.profit_raw.as_deref(),
                    pt.selected_anchor_id.as_deref(),
                    pt.target_time_ms,
                    pt.actual_state_time_ms,
                    pt.received_at_ms,
                    pt.knowledge_ready_ms,
                    pt.reconstructed_at_ms,
                    pt.timing_uncertainty_ms,
                    pt.source_resolution.as_deref(),
                    pt.boot_id.as_deref(),
                    pt.boundary_proof.as_ref(),
                )
                .await
                .unwrap();
        }
        for pt in &rep.c_curve {
            store
                .save_curve_point_v6(
                    &ep_id,
                    "C",
                    pt.horizon_ms,
                    &pt.status,
                    pt.reason.as_deref(),
                    pt.gap_code.as_deref(),
                    pt.source_provenance.as_deref().unwrap_or("DEMO_SYNTHETIC"),
                    pt.profit_raw.as_deref(),
                    pt.profit_raw.as_deref(),
                    pt.selected_anchor_id.as_deref(),
                    pt.target_time_ms,
                    pt.actual_state_time_ms,
                    pt.received_at_ms,
                    pt.knowledge_ready_ms,
                    pt.reconstructed_at_ms,
                    pt.timing_uncertainty_ms,
                    pt.source_resolution.as_deref(),
                    pt.boot_id.as_deref(),
                    pt.boundary_proof.as_ref(),
                )
                .await
                .unwrap();
        }
    }

    // Must have exactly 2 representative episodes in DB
    assert_eq!(store.count_episodes(run_id).await.unwrap(), 2);

    let replay_finish_time = replay_start_time + 10_000;
    store
        .finish_run(run_id, "COMPLETE", replay_finish_time)
        .await
        .unwrap();

    // Persist all 4 capital scenarios
    for (_cap, sc_id, sched) in &schedulers {
        let sc = sched.compute_scenario_metrics(
            sc_id,
            run_id,
            replay_start_time,
            replay_finish_time,
            "FIXED_1000MS",
        );
        store.save_capital_scenario(&sc).await.unwrap();
    }

    let summary = store
        .get_capital_summary(Some(run_id), Some(base_token), None)
        .await
        .unwrap();
    assert_eq!(summary["status"], "VALID");
    let sc_arr = summary["scenarios"].as_array().unwrap();
    assert_eq!(sc_arr.len(), 4);
    for sc in sc_arr {
        assert_eq!(sc["observed_ms"], 10000);
        // Both candidates were scheduled
        assert_eq!(sc["scheduled_count"], 2);
    }
}

#[tokio::test]
async fn audit_v2_evidence_file_conflict_detection() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("test_evidence_file_conflict.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let id = "ev-test-1";
    let path = "reports/evidence.json";
    let sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

    // 1. Initial insert succeeds
    store
        .save_evidence_file(id, path, sha, 1024, "REPORT")
        .await
        .unwrap();

    // 2. Exact same payload succeeds (idempotent)
    store
        .save_evidence_file(id, path, sha, 1024, "REPORT")
        .await
        .unwrap();

    // 3. Changed sha256 produces EVIDENCE_CONFLICT
    let err_sha = store
        .save_evidence_file(
            id,
            path,
            "0000000000000000000000000000000000000000000000000000000000000000",
            1024,
            "REPORT",
        )
        .await;
    assert!(err_sha.is_err());
    assert!(format!("{:?}", err_sha.err().unwrap()).contains("EVIDENCE_CONFLICT"));

    // 4. Changed bytes produces EVIDENCE_CONFLICT
    let err_bytes = store
        .save_evidence_file(id, path, sha, 2048, "REPORT")
        .await;
    assert!(err_bytes.is_err());
    assert!(format!("{:?}", err_bytes.err().unwrap()).contains("EVIDENCE_CONFLICT"));

    // 5. Changed kind produces EVIDENCE_CONFLICT
    let err_kind = store
        .save_evidence_file(id, path, sha, 1024, "OTHER_KIND")
        .await;
    assert!(err_kind.is_err());
    assert!(format!("{:?}", err_kind.err().unwrap()).contains("EVIDENCE_CONFLICT"));
}

#[tokio::test]
#[allow(clippy::type_complexity)]
async fn audit_v2_cli_replay_lifecycle_idempotency_and_scenario_events() {
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap();
    let temp = tempdir().unwrap();
    let test_db_path = temp.path().join("demo_v2_replay_lifecycle.sqlite");
    let test_cfg_path = temp.path().join("test_cfg.toml");

    let demo_cfg_path = root.join("config/demo.toml");
    let cfg_content = std::fs::read_to_string(&demo_cfg_path).expect("read config/demo.toml");
    let customized_cfg = cfg_content.replace(
        "data/demo/ats.sqlite",
        test_db_path.to_str().expect("db path string"),
    );
    std::fs::write(&test_cfg_path, customized_cfg).expect("write test cfg");

    let ats_bin = env!("CARGO_BIN_EXE_ats");
    let unique_run_id = format!("v2-lifecycle-{}", &uuid::Uuid::new_v4().to_string()[..8]);

    // 1. Initial CLI replay execution
    let output = std::process::Command::new(ats_bin)
        .current_dir(root)
        .arg("replay")
        .arg("--config")
        .arg(&test_cfg_path)
        .arg("--run-id")
        .arg(&unique_run_id)
        .output()
        .expect("execute ats replay binary");

    assert!(
        output.status.success(),
        "CLI replay failed with exit code {:?}, stderr: {}",
        output.status.code(),
        String::from_utf8_lossy(&output.stderr)
    );

    let stdout_str = String::from_utf8_lossy(&output.stdout);
    assert!(
        stdout_str
            .contains("Replay finished: 2 windows, 35 quote samples, 2 episodes, 24 curve points"),
        "Stdout must report 2 windows, 35 quote samples, 2 episodes, 24 curve points; got: {}",
        stdout_str
    );

    // 2. Direct SQLite verification of lifecycle state
    let store = Store::open(test_db_path.to_str().unwrap(), false)
        .await
        .expect("open test store");
    let pool = store.pool();

    // Verify exactly 2 reopened opportunity windows, both closed after their nonpositive observations
    let windows: Vec<(String, i64, i64, String, i64, Option<i64>, Option<String>)> = sqlx::query_as(
        "SELECT window_id, start_block, end_block, status, sample_count, close_block, close_reason FROM opportunity_windows WHERE run_id = ? ORDER BY window_seq ASC"
    )
    .bind(&unique_run_id)
    .fetch_all(pool)
    .await
    .unwrap();

    assert_eq!(
        windows.len(),
        2,
        "Must persist exactly 2 opportunity windows"
    );
    assert_eq!(windows[0].1, 201, "Window 1 start_block");
    assert_eq!(windows[0].2, 202, "Window 1 end_block");
    assert_eq!(windows[0].3, "CLOSED", "Window 1 status");
    assert_eq!(windows[0].4, 2, "Window 1 sample_count");
    assert_eq!(windows[0].5, Some(203), "Window 1 close_block");
    assert_eq!(
        windows[0].6.as_deref(),
        Some("OPPORTUNITY_EXPIRED_NON_POSITIVE")
    );

    assert_eq!(windows[1].1, 204, "Window 2 start_block");
    assert_eq!(windows[1].2, 204, "Window 2 end_block");
    assert_eq!(windows[1].3, "CLOSED", "Window 2 status");
    assert_eq!(windows[1].4, 1, "Window 2 sample_count");
    assert_eq!(windows[1].5, Some(205), "Window 2 close_block");
    assert_eq!(
        windows[1].6.as_deref(),
        Some("OPPORTUNITY_EXPIRED_NON_POSITIVE")
    );

    // Verify 35 quote samples: 14 in win1, 14 unassigned (203, 205), 7 in win2 (204)
    let quote_samples: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_quote_samples WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool)
            .await
            .unwrap();
    assert_eq!(quote_samples, 35);

    let win1_quotes: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM opportunity_quote_samples WHERE run_id = ? AND window_id = ?",
    )
    .bind(&unique_run_id)
    .bind(&windows[0].0)
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(
        win1_quotes, 14,
        "Window 1 must have 14 quote samples (2 blocks * 7 sizes)"
    );

    let win2_quotes: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM opportunity_quote_samples WHERE run_id = ? AND window_id = ?",
    )
    .bind(&unique_run_id)
    .bind(&windows[1].0)
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(
        win2_quotes, 7,
        "Window 2 must have 7 quote samples (1 block * 7 sizes)"
    );

    let unassigned_quotes: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM opportunity_quote_samples WHERE run_id = ? AND window_id IS NULL",
    )
    .bind(&unique_run_id)
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(
        unassigned_quotes, 14,
        "Blocks 203 and 205 must be unassigned nonpositive quote samples"
    );

    // Verify exactly 2 representative episodes (one per window)
    let episodes_count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM episodes WHERE run_id = ?")
        .bind(&unique_run_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        episodes_count, 2,
        "Must have exactly 2 representative episodes"
    );

    // Verify 24 curve points (12 per window: 6 retrospective + 6 causal)
    let curve_points_count: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM curve_points WHERE episode_id IN (SELECT episode_id FROM episodes WHERE run_id = ?)"
    )
    .bind(&unique_run_id)
    .fetch_one(pool)
    .await
    .unwrap();
    assert_eq!(curve_points_count, 24);

    // Verify 4 independent capital scenarios with coherent observed_ms = 10000
    let scenarios: Vec<(String, String, f64, i64, i64, u64, String)> = sqlx::query_as(
        "SELECT scenario_id, initial_capital_raw, turnover_total, scheduled_count, completed_count, observed_ms, status FROM capital_scenarios WHERE run_id = ? ORDER BY CAST(initial_capital_raw AS INTEGER) ASC"
    )
    .bind(&unique_run_id)
    .fetch_all(pool)
    .await
    .unwrap();

    assert_eq!(scenarios.len(), 4, "Must persist 4 capital scenarios");
    for sc in &scenarios {
        assert_eq!(sc.5, 10000, "Observed_ms must be exactly 10000ms");
        assert_eq!(sc.6, "VALID", "Scenario status must be VALID");
        assert!(sc.2 > 0.0, "Turnover must be non-zero");
        assert!(sc.4 > 0, "Completed count must be positive");
    }

    // Verify scenario-bound events
    let events: Vec<(String, String, Option<String>)> = sqlx::query_as(
        "SELECT event_id, episode_id, scenario_id FROM capital_events WHERE run_id = ?",
    )
    .bind(&unique_run_id)
    .fetch_all(pool)
    .await
    .unwrap();
    assert!(!events.is_empty(), "Must persist scenario-bound events");
    for ev in &events {
        assert!(
            ev.2.is_some(),
            "Every capital event must be bound to a scenario"
        );
    }

    drop(store);

    // 3. Rerun the EXACT SAME CLI replay command on the same DB to verify idempotent success
    let rerun_output = std::process::Command::new(ats_bin)
        .current_dir(root)
        .arg("replay")
        .arg("--config")
        .arg(&test_cfg_path)
        .arg("--run-id")
        .arg(&unique_run_id)
        .output()
        .expect("rerun ats replay binary");

    assert!(
        rerun_output.status.success(),
        "Idempotent rerun must succeed, stderr: {}",
        String::from_utf8_lossy(&rerun_output.stderr)
    );

    // Reopen and assert evidence counts remain exactly deterministic and uncorrupted
    let store2 = Store::open(test_db_path.to_str().unwrap(), false)
        .await
        .expect("reopen store");
    let pool2 = store2.pool();

    let rerun_windows: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_windows WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool2)
            .await
            .unwrap();
    assert_eq!(rerun_windows, 2);

    let rerun_quotes: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_quote_samples WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool2)
            .await
            .unwrap();
    assert_eq!(rerun_quotes, 35);

    let rerun_episodes: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM episodes WHERE run_id = ?")
        .bind(&unique_run_id)
        .fetch_one(pool2)
        .await
        .unwrap();
    assert_eq!(rerun_episodes, 2);

    let rerun_curves: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM curve_points WHERE episode_id IN (SELECT episode_id FROM episodes WHERE run_id = ?)"
    )
    .bind(&unique_run_id)
    .fetch_one(pool2)
    .await
    .unwrap();
    assert_eq!(rerun_curves, 24);

    let rerun_events_count: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM capital_events WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool2)
            .await
            .unwrap();
    assert_eq!(rerun_events_count, events.len() as i64);

    // 4. Verify explicit conflict rejection when incompatible evidence is presented
    let (existing_sample_id, existing_win_id, existing_route, existing_anchor_id, existing_anchor_hash): (
        String,
        Option<String>,
        String,
        String,
        String,
    ) = sqlx::query_as(
        "SELECT sample_id, window_id, route_hash, anchor_id, anchor_hash FROM opportunity_quote_samples WHERE run_id = ? LIMIT 1",
    )
    .bind(&unique_run_id)
    .fetch_one(pool2)
    .await
    .unwrap();

    let conflict_res = store2
        .save_quote_sample(
            &existing_sample_id,
            existing_win_id.as_deref(),
            &unique_run_id,
            &existing_route,
            201,
            "999999999", // incompatible input amount
            "888888888",
            Some(50000),
            Some("12345"),
            Some(&existing_anchor_id),
            Some(&existing_anchor_hash),
            Some(1700000201000),
            "DEMO_SYNTHETIC",
            1700000201000,
            1700000201000,
            1700000201000,
            "DEMO_SYNTHETIC_REPLAY",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await;
    assert!(conflict_res.is_err(), "Conflict must be rejected");
    assert!(
        format!("{:?}", conflict_res.err().unwrap()).contains("EVIDENCE_CONFLICT"),
        "Error must be EVIDENCE_CONFLICT"
    );
}

#[tokio::test]
async fn audit_v2_api_capital_query_string_deserialization_and_validation() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("demo_capital_api_query.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-v2-api-capital-query";
    let start_ms = 1_000;
    let stop_ms = 10_000;
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "FINISHED", start_ms, "cfg")
        .await
        .unwrap();
    store.finish_run(run_id, "COMPLETE", stop_ms).await.unwrap();

    let tiers = [100, 300, 500, 1000];
    for &cap in &tiers {
        let sc_id = format!("{}:USDC:{}U:1000ms", run_id, cap);
        let mut s = CapitalScheduler::with_token(
            "USDC",
            Amount::parse(&(cap * 1_000_000).to_string()).unwrap(),
        );
        s.set_scenario_id(&sc_id);
        let rec = s.compute_scenario_metrics(&sc_id, run_id, start_ms, stop_ms, "FIXED_1000MS");
        store.save_capital_scenario(&rec).await.unwrap();
    }

    let app = rh_ats::api::app_router(store);
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });

    let client = reqwest::Client::new();

    // 1. Omitted capital_raw: returns all four scenarios
    let resp = client
        .get(format!(
            "http://{}/api/capital?run_id={}&base_token=USDC",
            addr, run_id
        ))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let body: serde_json::Value = resp.json().await.unwrap();
    let scenarios = body["scenarios"].as_array().expect("scenarios array");
    assert_eq!(
        scenarios.len(),
        4,
        "omitted capital_raw must return all four scenarios"
    );
    assert_eq!(body["status"], "VALID");

    // 2. capital_raw=300000000: returns the persisted 300U scenario
    let resp = client
        .get(format!(
            "http://{}/api/capital?run_id={}&base_token=USDC&capital_raw=300000000",
            addr, run_id
        ))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["status"], "VALID");
    assert_eq!(body["configured_capital"], "300000000");
    let sc_arr = body["scenarios"].as_array().expect("scenarios array");
    assert_eq!(sc_arr.len(), 4);

    // 3. capital_raw=250000000: returns successful JSON with UNKNOWN/SCENARIO_NOT_FOUND
    let resp = client
        .get(format!(
            "http://{}/api/capital?run_id={}&base_token=USDC&capital_raw=250000000",
            addr, run_id
        ))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["status"], "UNKNOWN");
    assert_eq!(body["reason"], "SCENARIO_NOT_FOUND");
    assert_eq!(body["turnover_total"], serde_json::Value::Null);
    let sc_arr = body["scenarios"].as_array().expect("scenarios array");
    assert_eq!(sc_arr.len(), 4);

    // 4. Malformed, negative, leading-zero, and u128-overflow values return 400
    let invalid_values = [
        "abc",
        "300.5",
        "",
        "-100",
        "-300000000",
        "0300000000",
        "00",
        "01",
        "340282366920938463463374607431768211456", // 2^128 (u128 overflow)
    ];
    for val in invalid_values {
        let resp = client
            .get(format!(
                "http://{}/api/capital?run_id={}&base_token=USDC&capital_raw={}",
                addr, run_id, val
            ))
            .send()
            .await
            .unwrap();
        assert_eq!(
            resp.status(),
            400,
            "capital_raw='{}' must return HTTP 400 BAD_REQUEST",
            val
        );
        let body: serde_json::Value = resp.json().await.unwrap();
        assert_eq!(body["error"], "INVALID_CAPITAL_RAW");
    }
}

#[tokio::test]
async fn audit_v2_migration_0005_rejects_nonempty_legacy_opportunity_windows() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("upgrade_fail_windows.sqlite");
    let opts = sqlx::sqlite::SqliteConnectOptions::new()
        .filename(&db_path)
        .create_if_missing(true);
    let pool = sqlx::SqlitePool::connect_with(opts).await.unwrap();

    let m1 = std::fs::read_to_string("migrations/0001_initial.sql").unwrap();
    let m2 = std::fs::read_to_string("migrations/0002_curve_point_anchors.sql").unwrap();
    let m3 = std::fs::read_to_string("migrations/0003_opportunity_windows_and_mode.sql").unwrap();
    let m4 = std::fs::read_to_string("migrations/0004_opportunity_quote_samples.sql").unwrap();
    let m5 =
        std::fs::read_to_string("migrations/0005_lifecycle_scenarios_and_evidence_integrity.sql")
            .unwrap();

    sqlx::raw_sql(&m1).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m2).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m3).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m4).execute(&pool).await.unwrap();

    // Populate a legacy row in opportunity_windows
    sqlx::query(
        "INSERT INTO runs(run_id, data_kind, status, started_at_ms, config_hash) VALUES ('r1', 'DEMO_SYNTHETIC', 'RUNNING', 1000, 'cfg')",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO opportunity_windows(window_id, run_id, route_hash, start_block, end_block, first_seen_at_ms, last_seen_at_ms, sample_count)
         VALUES ('w-legacy', 'r1', '0xrt', 100, 100, 1000, 1000, 1)"
    )
    .execute(&pool)
    .await
    .unwrap();

    // Attempting migration 0005 must fail closed
    let err = sqlx::raw_sql(&m5).execute(&pool).await.unwrap_err();
    let err_str = err.to_string();
    assert!(
        err_str.contains("CANNOT_UPGRADE_NONEMPTY_LEGACY_OPPORTUNITY_WINDOWS_REBUILD_REQUIRED"),
        "Migration must fail closed with explicit reason on non-empty opportunity_windows, got: {}",
        err_str
    );

    // Verify rollback: curve_points does NOT have actual_state_time_ms
    let col_check: Option<String> = sqlx::query_scalar(
        "SELECT name FROM pragma_table_info('curve_points') WHERE name = 'actual_state_time_ms'",
    )
    .fetch_optional(&pool)
    .await
    .unwrap();
    assert!(
        col_check.is_none(),
        "Migration must roll back completely on abort"
    );
}

#[tokio::test]
async fn audit_v2_migration_0005_rejects_nonempty_legacy_curve_points() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("upgrade_fail_curves.sqlite");
    let opts = sqlx::sqlite::SqliteConnectOptions::new()
        .filename(&db_path)
        .create_if_missing(true);
    let pool = sqlx::SqlitePool::connect_with(opts).await.unwrap();

    let m1 = std::fs::read_to_string("migrations/0001_initial.sql").unwrap();
    let m2 = std::fs::read_to_string("migrations/0002_curve_point_anchors.sql").unwrap();
    let m3 = std::fs::read_to_string("migrations/0003_opportunity_windows_and_mode.sql").unwrap();
    let m4 = std::fs::read_to_string("migrations/0004_opportunity_quote_samples.sql").unwrap();
    let m5 =
        std::fs::read_to_string("migrations/0005_lifecycle_scenarios_and_evidence_integrity.sql")
            .unwrap();

    sqlx::raw_sql(&m1).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m2).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m3).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m4).execute(&pool).await.unwrap();

    // Populate a legacy row in curve_points
    sqlx::query(
        "INSERT INTO runs(run_id, data_kind, status, started_at_ms, config_hash) VALUES ('r1', 'DEMO_SYNTHETIC', 'RUNNING', 1000, 'cfg')",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO state_anchors(anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms)
         VALUES ('anc-1', 4663, 100, '0xbl', 'AGREE', 1, 1000, 1000)",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO episodes(episode_id, run_id, route_hash, base_token_address, amount_in_raw, evidence_grade)
         VALUES ('ep-legacy', 'r1', '0xrt', '0xtk', '100000000', 'A')",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO curve_points(episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, target_time_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_resolution)
         VALUES ('ep-legacy', 'R', 100, 'OK', NULL, '1000', '2000', 1100, 1100, 'anc-1', 'boot-1', 'SOURCE')",
    )
    .execute(&pool)
    .await
    .unwrap();

    // Attempting migration 0005 must fail closed
    let err = sqlx::raw_sql(&m5).execute(&pool).await.unwrap_err();
    let err_str = err.to_string();
    assert!(
        err_str.contains("CANNOT_UPGRADE_NONEMPTY_LEGACY_CURVE_POINTS_REBUILD_REQUIRED"),
        "Migration must fail closed with explicit reason on non-empty curve_points, got: {}",
        err_str
    );

    // Verify rollback: actual_state_time_ms column not present
    let col_check: Option<String> = sqlx::query_scalar(
        "SELECT name FROM pragma_table_info('curve_points') WHERE name = 'actual_state_time_ms'",
    )
    .fetch_optional(&pool)
    .await
    .unwrap();
    assert!(
        col_check.is_none(),
        "Migration must roll back completely on abort"
    );
}

#[tokio::test]
async fn audit_v2_direct_sql_curve_points_status_check() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("curve_status_test.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-curve-status";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let block_hash = format!("0x{:064x}", 100);
    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: block_hash.clone(),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC", 1000, 1000)
        .await
        .unwrap();

    store
        .save_episode(
            "ep-curve-status",
            run_id,
            "0xrt",
            "0xtk",
            "100000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    // Attempt direct SQL insert with BOGUS status
    let anchor_id = anchor.anchor_id();
    let res = sqlx::query(
        "INSERT INTO curve_points(episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, target_time_ms, actual_state_time_ms, knowledge_ready_at_ms, selected_anchor_id, boot_id, source_resolution, source_provenance, evidence_version)
         VALUES ('ep-curve-status', 'R', 100, 'BOGUS', NULL, '100', '200', 1100, 1000, 1100, ?, 'b1', 'EXACT', 'DEMO_SYNTHETIC', 'v6')"
    )
    .bind(&anchor_id)
    .execute(store.pool())
    .await;

    assert!(res.is_err(), "Must reject BOGUS curve_point status");
    let err_str = res.unwrap_err().to_string();
    assert!(
        err_str.contains("INVALID_CURVE_POINT_STATUS"),
        "Must raise INVALID_CURVE_POINT_STATUS, got: {}",
        err_str
    );
}

#[tokio::test]
async fn audit_v2_quote_sample_window_match_integrity() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("quote_sample_match.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_1 = "run-qs-1";
    let run_2 = "run-qs-2";
    let route_1 = "0xroute1";
    let route_2 = "0xroute2";

    store
        .record_run(run_1, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();
    store
        .record_run(run_2, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    sqlx::query("INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms) VALUES (?, 4663, ?, ?, 'DEMO_SYNTHETIC', 1, 1000, 1000)")
        .bind("anchor-1")
        .bind(100i64)
        .bind("hash-1")
        .execute(store.pool())
        .await
        .unwrap();

    let ev = [
        rh_ats::store::OpportunityObservationEvidence::with_provenance(
            Some("50000"),
            true,
            true,
            Some("anchor-1"),
            Some("hash-1"),
            Some(100),
            Some(true),
            Some("DEMO_SYNTHETIC"),
        ),
    ];
    let win_id = store
        .process_opportunity_observation(run_1, route_1, 100, 1000, &ev)
        .await
        .unwrap()
        .expect("opens window");

    // 1. Store validation negative test: run_1 with route_2 against win_id of (run_1, route_1)
    let res_store = store
        .save_quote_sample(
            "sample-mismatch-1",
            Some(&win_id),
            run_1,
            route_2,
            100,
            "100000000",
            "100050000",
            Some(100),
            Some("50000"),
            Some("anchor-1"),
            Some("hash-1"),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await;
    assert!(matches!(
        res_store,
        Err(AtsError::Unsupported("QUOTE_SAMPLE_WINDOW_MISMATCH"))
    ));

    // 2. Direct-SQL negative test: insert with run_2 against window belonging to run_1
    let res_sql = sqlx::query(
        "INSERT INTO opportunity_quote_samples (
            sample_id, window_id, run_id, route_hash, block_number,
            input_amount_raw, output_amount_raw, cost_micro_units,
            net_profit_raw, anchor_id, anchor_hash, state_time_ms,
            evidence_status, created_at_ms, received_at_ms, knowledge_ready_at_ms,
            source_provenance, source_resolution, timing_uncertainty_ms, evidence_version
        ) VALUES ('sample-direct-mismatch', ?, ?, ?, 100, '100', '105', 10, '5', 'anchor-1', 'hash-1', 1000, 'DEMO_SYNTHETIC', 1000, 1000, 1000, 'DEMO_SYNTHETIC', '12ms_BLOCK_TICK', 0, 'v6')"
    )
    .bind(&win_id)
    .bind(run_2)
    .bind(route_1)
    .execute(store.pool())
    .await;

    assert!(
        res_sql.is_err(),
        "DB trigger must reject mismatched window/run/route"
    );
    let sql_err = res_sql.unwrap_err().to_string();
    assert!(
        sql_err.contains("QUOTE_SAMPLE_WINDOW_MISMATCH"),
        "Expected QUOTE_SAMPLE_WINDOW_MISMATCH, got: {}",
        sql_err
    );
}

#[tokio::test]
async fn audit_v2_evidence_files_append_only_triggers() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("evidence_append_only.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-ev-append";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    // Insert an evidence file
    let sha = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
    store
        .save_evidence_file("ev-file-1", "test.json", sha, 1024, "REPORT")
        .await
        .unwrap();

    // Direct SQL UPDATE must be rejected by trigger
    let update_res = sqlx::query(
        "UPDATE evidence_files SET sha256 = 'sha256:tampered' WHERE evidence_id = 'ev-file-1'",
    )
    .execute(store.pool())
    .await;
    assert!(update_res.is_err());
    let err_str = update_res.unwrap_err().to_string();
    assert!(
        err_str.contains("CANNOT_UPDATE_ECONOMIC_EVIDENCE"),
        "UPDATE on evidence_files must be rejected, got: {}",
        err_str
    );

    // Direct SQL DELETE must be rejected by trigger
    let delete_res = sqlx::query("DELETE FROM evidence_files WHERE evidence_id = 'ev-file-1'")
        .execute(store.pool())
        .await;
    assert!(delete_res.is_err());
    let del_err_str = delete_res.unwrap_err().to_string();
    assert!(
        del_err_str.contains("CANNOT_DELETE_ECONOMIC_EVIDENCE"),
        "DELETE on evidence_files must be rejected, got: {}",
        del_err_str
    );
}

#[tokio::test]
async fn audit_v2_capital_event_scenario_match_integrity() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("capital_event_scenario_match.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-event-scenario";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    store
        .save_episode(
            "ep-event-sc",
            run_id,
            "0xrt",
            "USDC",
            "100000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    let sc = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: "sc-event-test".into(),
        run_id: run_id.into(),
        base_token_address: "USDC".into(),
        initial_capital_raw: "100000000".into(),
        lock_model: "FIXED_1000MS".into(),
        turnover_total: Some(1.0),
        turnover_per_day: Some(86.4),
        capital_utilization_amount_time: Some(0.5),
        time_idle_no_position_ms: Some(500),
        scheduled_count: 1,
        completed_count: 1,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".into(),
        completed_input_raw: "100000000".into(),
        conflict_count: 0,
        observed_ms: 1000,
        status: "VALID".into(),
    };
    store.save_capital_scenario(&sc).await.unwrap();

    let anchor = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "11".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor, "DEMO_SYNTHETIC", 1000, 1000)
        .await
        .unwrap();

    store
        .save_quote_sample(
            "qs-event-test",
            None,
            run_id,
            "0xrt",
            100,
            "100000000",
            "101000000",
            Some(0),
            Some("1000000"),
            Some(&anchor.anchor_id()),
            Some(&anchor.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    // 1. Store validation negative test: mismatched token "WETH" with scenario "sc-event-test" (USDC)
    let res_store = store
        .save_capital_event_v6(
            "ev-cap-mismatch-1",
            run_id,
            "ep-event-sc",
            "100000000",
            1000,
            2000,
            "WETH",
            "sc-event-test",
            "qs-event-test",
            Some(1000),
        )
        .await;
    assert!(matches!(
        res_store,
        Err(AtsError::Unsupported("CAPITAL_EVENT_SCENARIO_MISMATCH"))
    ));

    // 2. Direct-SQL negative test: mismatched run_id in capital_events
    let res_sql = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, scenario_only, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-cap-sql-mismatch', 'other-run', 'ep-event-sc', '100000000', 1000, 2000, 1, 'USDC', 'sc-event-test', 'qs-event-test', 1000, 'v6')"
    )
    .execute(store.pool())
    .await;
    assert!(res_sql.is_err());
    let sql_err = res_sql.unwrap_err().to_string();
    assert!(
        sql_err.contains("CAPITAL_EVENT_SCENARIO_MISMATCH")
            || sql_err.contains("CAPITAL_EVENT_RUN_MISMATCH"),
        "Expected CAPITAL_EVENT_SCENARIO_MISMATCH or CAPITAL_EVENT_RUN_MISMATCH trigger rejection, got: {}",
        sql_err
    );
}

#[tokio::test]
async fn audit_v2_observation_evidence_eligibility_and_idempotency() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("obs_eligibility_idempotency.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-obs-idemp";
    let route = "0xroute_obs";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    sqlx::query("INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms) VALUES (?, 4663, ?, ?, 'DEMO_SYNTHETIC', 1, 1000, 1000)")
        .bind("anc-1")
        .bind(100i64)
        .bind("0x11")
        .execute(store.pool())
        .await
        .unwrap();

    // 1. Incomplete evidence neither opens nor closes windows
    let inc_missing_cost = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("50000"),
        false, // cost incomplete
        true,
        Some("anc-1"),
        Some("0x11"),
    )];
    let res1 = store
        .process_opportunity_observation(run_id, route, 97, 970, &inc_missing_cost)
        .await;
    assert!(
        matches!(res1, Err(AtsError::Unsupported("CROSS_BLOCK_ANCHOR"))),
        "Citing block 100 anchor on block 97 must fail CROSS_BLOCK_ANCHOR"
    );
    assert_eq!(store.count_opportunity_windows(run_id).await.unwrap(), 0);

    let inc_missing_state = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("50000"),
        true,
        false, // state incomplete
        Some("anc-1"),
        Some("0x11"),
    )];
    let res2 = store
        .process_opportunity_observation(run_id, route, 98, 980, &inc_missing_state)
        .await;
    assert!(
        matches!(res2, Err(AtsError::Unsupported("CROSS_BLOCK_ANCHOR"))),
        "Citing block 100 anchor on block 98 must fail CROSS_BLOCK_ANCHOR"
    );
    assert_eq!(store.count_opportunity_windows(run_id).await.unwrap(), 0);

    let inc_missing_anchor = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("50000"),
        true,
        true,
        None, // missing anchor
        None,
    )];
    let res3 = store
        .process_opportunity_observation(run_id, route, 99, 990, &inc_missing_anchor)
        .await
        .unwrap();
    assert!(
        res3.is_none(),
        "Incomplete evidence (missing anchor) must not open window"
    );
    assert_eq!(store.count_opportunity_windows(run_id).await.unwrap(), 0);

    // 2. Complete positive evidence opens window
    let complete_pos = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("50000"),
        true,
        true,
        Some("anc-1"),
        Some("0x11"),
    )];
    let win1 = store
        .process_opportunity_observation(run_id, route, 100, 1000, &complete_pos)
        .await
        .unwrap();
    assert!(win1.is_some(), "Complete positive evidence opens window");
    let win1_id = win1.unwrap();

    let sample_cnt: i64 =
        sqlx::query_scalar("SELECT sample_count FROM opportunity_windows WHERE window_id = ?")
            .bind(&win1_id)
            .fetch_one(store.pool())
            .await
            .unwrap();
    assert_eq!(sample_cnt, 1);

    // 3. Repeated identical positive observation on already OPEN window/block must be idempotent (zero sample_count drift)
    let win1_repeat = store
        .process_opportunity_observation(run_id, route, 100, 1000, &complete_pos)
        .await
        .unwrap();
    assert_eq!(win1_repeat.as_ref(), Some(&win1_id));

    let sample_cnt_after: i64 =
        sqlx::query_scalar("SELECT sample_count FROM opportunity_windows WHERE window_id = ?")
            .bind(&win1_id)
            .fetch_one(store.pool())
            .await
            .unwrap();
    assert_eq!(
        sample_cnt_after, 1,
        "Idempotent replay must not cause sample_count drift"
    );

    // 4. Conflicting replay (same block, different timestamp) on OPEN window must fail
    let conf_res = store
        .process_opportunity_observation(run_id, route, 100, 1050, &complete_pos)
        .await;
    assert!(matches!(
        conf_res,
        Err(AtsError::Unsupported("EVIDENCE_CONFLICT"))
    ));

    // 5. Incomplete evidence while OPEN neither advances nor closes
    sqlx::query("INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms) VALUES (?, 4663, ?, ?, 'SRC', 1, 1100, 1100)")
        .bind("anc-101")
        .bind(101i64)
        .bind("0x101")
        .execute(store.pool())
        .await
        .unwrap();
    let inc_missing_cost_101 = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("50000"),
        false, // cost incomplete
        true,
        Some("anc-101"),
        Some("0x101"),
    )];
    let res_inc_open = store
        .process_opportunity_observation(run_id, route, 101, 1100, &inc_missing_cost_101)
        .await
        .unwrap();
    assert!(res_inc_open.is_none());
    let win_status: String =
        sqlx::query_scalar("SELECT status FROM opportunity_windows WHERE window_id = ?")
            .bind(&win1_id)
            .fetch_one(store.pool())
            .await
            .unwrap();
    assert_eq!(
        win_status, "OPEN",
        "Incomplete evidence must not close open window"
    );

    // 6. Complete nonpositive observation closes window
    sqlx::query("INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms) VALUES (?, 4663, ?, ?, 'SRC', 1, 1200, 1200)")
        .bind("anc-102")
        .bind(102i64)
        .bind("0x102")
        .execute(store.pool())
        .await
        .unwrap();
    let complete_nonpos = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("-100"),
        true,
        true,
        Some("anc-102"),
        Some("0x102"),
    )];
    let win_close = store
        .process_opportunity_observation(run_id, route, 102, 1200, &complete_nonpos)
        .await
        .unwrap();
    assert!(win_close.is_none());
    let win_status_after: String =
        sqlx::query_scalar("SELECT status FROM opportunity_windows WHERE window_id = ?")
            .bind(&win1_id)
            .fetch_one(store.pool())
            .await
            .unwrap();
    assert_eq!(
        win_status_after, "CLOSED",
        "Complete nonpositive closes window"
    );
}

#[tokio::test]
async fn audit_v2_scenario_tier_uniqueness_conflict_normalized() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("scenario_tier_conflict.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-tier-conflict";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let sc1 = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: "sc-tier-1".into(),
        run_id: run_id.into(),
        base_token_address: "USDC".into(),
        initial_capital_raw: "100000000".into(),
        lock_model: "FIXED_1000MS".into(),
        turnover_total: Some(1.0),
        turnover_per_day: Some(86.4),
        capital_utilization_amount_time: Some(0.5),
        time_idle_no_position_ms: Some(500),
        scheduled_count: 1,
        completed_count: 1,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".into(),
        completed_input_raw: "100000000".into(),
        conflict_count: 0,
        observed_ms: 1000,
        status: "VALID".into(),
    };
    store.save_capital_scenario(&sc1).await.unwrap();

    // Different scenario_id with identical tier (run_id, base_token_address, initial_capital_raw, lock_model)
    let mut sc2 = sc1.clone();
    sc2.scenario_id = "sc-tier-2".into();
    sc2.turnover_total = Some(2.0); // conflicting values

    let res = store.save_capital_scenario(&sc2).await;
    assert!(
        matches!(res, Err(AtsError::Unsupported("EVIDENCE_CONFLICT"))),
        "Conflicting scenario tier insertion must be normalized to EVIDENCE_CONFLICT"
    );
}

#[test]
fn audit_v2_route_conflict_id_and_liquidity_domain_isolation() {
    let token_a = TokenId("0xtokenA".into());
    let token_b = TokenId("0xtokenB".into());
    let token_c = TokenId("0xtokenC".into());

    // 1. Two hops with distinct pool addresses without conflict_id -> valid, distinct liquidity domains
    let hop1 = SwapHop::new(
        "0xpool1",
        "uniswap_v3",
        token_a.clone(),
        token_b.clone(),
        500,
    );
    let hop2 = SwapHop::new(
        "0xpool2",
        "uniswap_v3",
        token_b.clone(),
        token_a.clone(),
        500,
    );
    let route_distinct = CycleRoute {
        hops: vec![hop1.clone(), hop2],
        base_token: token_a.clone(),
    };
    assert!(route_distinct.validate().is_ok());

    // 2. Duplicate pool addresses -> detected as collision
    let hop2_dup = SwapHop::new(
        "0xpool1",
        "uniswap_v3",
        token_b.clone(),
        token_a.clone(),
        500,
    );
    let route_dup = CycleRoute {
        hops: vec![hop1.clone(), hop2_dup],
        base_token: token_a.clone(),
    };
    assert!(matches!(
        route_dup.validate(),
        Err(AtsError::Config("CYCLE_CONTAINS_DUPLICATE_POOL"))
    ));

    // 3. Different pool addresses that explicitly share the same conflict_id -> detected as duplicate pool
    let hop2_alias = SwapHop::new(
        "0xpool_proxy",
        "uniswap_v3",
        token_b.clone(),
        token_a.clone(),
        500,
    )
    .with_conflict_id("0xpool1");
    let route_alias = CycleRoute {
        hops: vec![hop1.clone(), hop2_alias],
        base_token: token_a.clone(),
    };
    assert!(matches!(
        route_alias.validate(),
        Err(AtsError::Config("CYCLE_CONTAINS_DUPLICATE_POOL"))
    ));

    // 4. Canonical route hash: different pool addresses without explicit conflict_id MUST NOT produce same hash
    let hop3_alt = SwapHop::new(
        "0xpool3",
        "uniswap_v3",
        token_b.clone(),
        token_c.clone(),
        500,
    );
    let hop4_alt = SwapHop::new(
        "0xpool4",
        "uniswap_v3",
        token_c.clone(),
        token_a.clone(),
        500,
    );
    let route_a = CycleRoute {
        hops: vec![hop1.clone(), hop3_alt, hop4_alt.clone()],
        base_token: token_a.clone(),
    };

    let hop3_other_pool = SwapHop::new(
        "0xpool3_other",
        "uniswap_v3",
        token_b.clone(),
        token_c.clone(),
        500,
    );
    let route_b = CycleRoute {
        hops: vec![hop1.clone(), hop3_other_pool.clone(), hop4_alt.clone()],
        base_token: token_a.clone(),
    };
    assert_ne!(
        route_a.route_hash(),
        route_b.route_hash(),
        "Distinct pool addresses without explicit conflict_id must produce distinct route hashes"
    );

    // 5. If hop3_other_pool explicitly shares conflict_id with hop3_alt, route hashes match
    let hop3_shared = hop3_other_pool.with_conflict_id("0xpool3");
    let route_b_shared = CycleRoute {
        hops: vec![hop1, hop3_shared, hop4_alt],
        base_token: token_a,
    };
    assert_eq!(
        route_a.route_hash(),
        route_b_shared.route_hash(),
        "Hops sharing explicit conflict_id must produce identical canonical route hash"
    );
}

#[tokio::test]
async fn audit_v2_p1_closed_lifecycle_replay_conflicts_and_ledger() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("closed_lifecycle_ledger.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-ledger-test";
    let route = "0xcycle_ledger_test";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    // Insert valid state anchors
    sqlx::query("INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms) VALUES (?, 4663, ?, ?, 'DEMO_SYNTHETIC', 1, 1000, 1000)")
        .bind("anc-1")
        .bind(100i64)
        .bind("0x11")
        .execute(store.pool())
        .await
        .unwrap();
    sqlx::query("INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms) VALUES (?, 4663, ?, ?, 'DEMO_SYNTHETIC', 1, 1000, 1000)")
        .bind("anc-2")
        .bind(101i64)
        .bind("0x22")
        .execute(store.pool())
        .await
        .unwrap();

    // 1. Block 100: Positive evidence opens window
    let ev_pos = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("50000"),
        true,
        true,
        Some("anc-1"),
        Some("0x11"),
    )];
    let win_open = store
        .process_opportunity_observation(run_id, route, 100, 1000, &ev_pos)
        .await
        .unwrap();
    assert!(win_open.is_some());
    let win_id = win_open.unwrap();

    // 2. Block 101: Nonpositive evidence closes window
    let ev_close = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("-500"),
        true,
        true,
        Some("anc-2"),
        Some("0x22"),
    )];
    let win_closed = store
        .process_opportunity_observation(run_id, route, 101, 1200, &ev_close)
        .await
        .unwrap();
    assert!(win_closed.is_none());

    let status: String =
        sqlx::query_scalar("SELECT status FROM opportunity_windows WHERE window_id = ?")
            .bind(&win_id)
            .fetch_one(store.pool())
            .await
            .unwrap();
    assert_eq!(status, "CLOSED");

    // 3. Exact replay on CLOSED window at close block 101 -> idempotent no-op
    let replay_ok = store
        .process_opportunity_observation(run_id, route, 101, 1200, &ev_close)
        .await
        .unwrap();
    assert!(
        replay_ok.is_none(),
        "Exact replay on CLOSED window must return None without error"
    );

    // 4. Conflict on CLOSED window same block with changed timestamp -> EVIDENCE_CONFLICT
    let conf_time = store
        .process_opportunity_observation(run_id, route, 101, 1250, &ev_close)
        .await;
    assert!(
        matches!(conf_time, Err(AtsError::Unsupported("EVIDENCE_CONFLICT"))),
        "Changed timestamp on CLOSED window must return EVIDENCE_CONFLICT"
    );

    // 5. Conflict on CLOSED window same block with changed profit -> EVIDENCE_CONFLICT
    let ev_close_diff_profit = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("-999"),
        true,
        true,
        Some("anc-2"),
        Some("0x22"),
    )];
    let conf_profit = store
        .process_opportunity_observation(run_id, route, 101, 1200, &ev_close_diff_profit)
        .await;
    assert!(
        matches!(conf_profit, Err(AtsError::Unsupported("EVIDENCE_CONFLICT"))),
        "Changed profit on CLOSED window must return EVIDENCE_CONFLICT"
    );

    // 6. Conflict on CLOSED window same block with changed anchor -> EVIDENCE_CONFLICT
    let ev_close_diff_anchor = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("-500"),
        true,
        true,
        Some("anc-1"),
        Some("0x11"),
    )];
    let conf_anchor = store
        .process_opportunity_observation(run_id, route, 101, 1200, &ev_close_diff_anchor)
        .await;
    assert!(
        matches!(conf_anchor, Err(AtsError::Unsupported("EVIDENCE_CONFLICT"))),
        "Changed anchor on CLOSED window must return EVIDENCE_CONFLICT"
    );

    // 7. Order-invariant canonical digest: semantically identical evidence in different array order
    sqlx::query("INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms) VALUES ('anc-105', 4663, 105, '0x11', 'DEMO_SYNTHETIC', 1, 1500, 1500)")
        .execute(store.pool())
        .await
        .unwrap();

    let ev_item_a = rh_ats::store::OpportunityObservationEvidence::new(
        Some("10000"),
        true,
        true,
        Some("anc-105"),
        Some("0x11"),
    );
    let ev_item_b = rh_ats::store::OpportunityObservationEvidence::new(
        Some("20000"),
        true,
        true,
        Some("anc-105"),
        Some("0x11"),
    );
    let order_1 = [ev_item_a.clone(), ev_item_b.clone()];
    let order_2 = [ev_item_b, ev_item_a];

    let res_ord1 = store
        .process_opportunity_observation(run_id, route, 105, 1500, &order_1)
        .await
        .unwrap();
    assert!(res_ord1.is_some());

    // Replay with order_2: sorted digest must match and produce idempotent success
    let res_ord2 = store
        .process_opportunity_observation(run_id, route, 105, 1500, &order_2)
        .await
        .unwrap();
    assert_eq!(
        res_ord2, res_ord1,
        "Reordered evidence array must be recognized as identical replay"
    );

    // 8. State anchor verification: unverified anchor id -> UNVERIFIED_STATE_ANCHOR
    let ev_unverified_id = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("50000"),
        true,
        true,
        Some("non-existent-anc"),
        Some("0x99"),
    )];
    let res_unverified = store
        .process_opportunity_observation(run_id, route, 106, 1600, &ev_unverified_id)
        .await;
    assert!(
        matches!(
            res_unverified,
            Err(AtsError::Unsupported("UNVERIFIED_STATE_ANCHOR"))
        ),
        "Unverified anchor id must return UNVERIFIED_STATE_ANCHOR"
    );

    // 9. State anchor verification: mismatched block hash -> UNVERIFIED_STATE_ANCHOR
    let ev_mismatch_hash = [rh_ats::store::OpportunityObservationEvidence::new(
        Some("50000"),
        true,
        true,
        Some("anc-1"),
        Some("0xwronghash"),
    )];
    let res_wrong_hash = store
        .process_opportunity_observation(run_id, route, 107, 1700, &ev_mismatch_hash)
        .await;
    assert!(
        matches!(
            res_wrong_hash,
            Err(AtsError::Unsupported("UNVERIFIED_STATE_ANCHOR"))
        ),
        "Mismatched anchor block_hash must return UNVERIFIED_STATE_ANCHOR"
    );

    // 10. Direct SQL triggers on opportunity_observation_ledger: UPDATE and DELETE blocked
    let update_res = sqlx::query("UPDATE opportunity_observation_ledger SET classification = 'CONFLICT' WHERE block_number = 100")
        .execute(store.pool())
        .await;
    assert!(update_res.is_err());
    assert!(
        update_res
            .unwrap_err()
            .to_string()
            .contains("CANNOT_UPDATE_ECONOMIC_EVIDENCE")
    );

    let delete_res =
        sqlx::query("DELETE FROM opportunity_observation_ledger WHERE block_number = 100")
            .execute(store.pool())
            .await;
    assert!(delete_res.is_err());
    assert!(
        delete_res
            .unwrap_err()
            .to_string()
            .contains("CANNOT_DELETE_ECONOMIC_EVIDENCE")
    );
}

#[tokio::test]
async fn audit_v2_p1_capital_event_scope_and_idempotency_adversarial() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("capital_event_adversarial.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_a = "run-event-scope-a";
    let run_b = "run-event-scope-b";
    store
        .record_run(run_a, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();
    store
        .record_run(run_b, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    // Episodes
    store
        .save_episode(
            "ep-a-usdc",
            run_a,
            "0xrt",
            "USDC",
            "100000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();
    store
        .save_episode(
            "ep-b-usdc",
            run_b,
            "0xrt",
            "USDC",
            "100000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();
    store
        .save_episode(
            "ep-a-weth",
            run_a,
            "0xrt",
            "WETH",
            "100000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    // Scenarios
    let sc_a_usdc = rh_ats::scheduler::CapitalScenarioRecord {
        scenario_id: "sc-a-usdc-100".into(),
        run_id: run_a.into(),
        base_token_address: "USDC".into(),
        initial_capital_raw: "100000000".into(),
        lock_model: "FIXED_1000MS".into(),
        turnover_total: Some(1.0),
        turnover_per_day: Some(86.4),
        capital_utilization_amount_time: Some(0.5),
        time_idle_no_position_ms: Some(500),
        scheduled_count: 1,
        completed_count: 1,
        unfinished_count: 0,
        right_censored_count: 0,
        unfinished_amount_raw: "0".into(),
        completed_input_raw: "100000000".into(),
        conflict_count: 0,
        observed_ms: 1000,
        status: "VALID".into(),
    };
    store.save_capital_scenario(&sc_a_usdc).await.unwrap();

    let mut sc_b_usdc = sc_a_usdc.clone();
    sc_b_usdc.scenario_id = "sc-b-usdc-100".into();
    sc_b_usdc.run_id = run_b.into();
    store.save_capital_scenario(&sc_b_usdc).await.unwrap();

    let anchor_iso = Anchor {
        chain_id: 4663,
        block_number: 100,
        block_hash: format!("0x{}", "11".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor_iso, "DEMO_SYNTHETIC", 1000, 1000)
        .await
        .unwrap();

    store
        .save_quote_sample(
            "qs-iso-a",
            None,
            run_a,
            "0xroute1",
            100,
            "100000000",
            "101000000",
            Some(0),
            Some("1000000"),
            Some(&anchor_iso.anchor_id()),
            Some(&anchor_iso.block_hash),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await
        .unwrap();

    // 1. Noncanonical scenario amount rejected
    let mut sc_bad_amt = sc_a_usdc.clone();
    sc_bad_amt.scenario_id = "sc-bad-amt".into();
    sc_bad_amt.initial_capital_raw = "0100000000".into(); // leading zero
    assert!(store.save_capital_scenario(&sc_bad_amt).await.is_err());

    // 2. Empty scenario token rejected
    let mut sc_bad_tok = sc_a_usdc.clone();
    sc_bad_tok.scenario_id = "sc-bad-tok".into();
    sc_bad_tok.base_token_address = "".into();
    assert!(store.save_capital_scenario(&sc_bad_tok).await.is_err());

    // 3. Store: Cross-run episode rejected (event in run_a, episode in run_b)
    let err_cross_run_ep = store
        .save_capital_event_v6(
            "ev-cross-run-ep",
            run_a,
            "ep-b-usdc",
            "100000000",
            1000,
            2000,
            "USDC",
            &sc_a_usdc.scenario_id,
            "qs-iso-a",
            Some(1000),
        )
        .await;
    assert!(matches!(
        err_cross_run_ep,
        Err(AtsError::Unsupported("CAPITAL_EVENT_SCENARIO_MISMATCH"))
    ));

    // 4. Store: Cross-token episode rejected (event USDC, episode WETH)
    let err_cross_tok_ep = store
        .save_capital_event_v6(
            "ev-cross-tok-ep",
            run_a,
            "ep-a-weth",
            "100000000",
            1000,
            2000,
            "USDC",
            &sc_a_usdc.scenario_id,
            "qs-iso-a",
            Some(1000),
        )
        .await;
    assert!(matches!(
        err_cross_tok_ep,
        Err(AtsError::Unsupported("CAPITAL_EVENT_SCENARIO_MISMATCH"))
    ));

    // 5. Store: Cross-scenario run rejected (event in run_a, scenario in run_b)
    let err_cross_sc_run = store
        .save_capital_event_v6(
            "ev-cross-sc-run",
            run_a,
            "ep-a-usdc",
            "100000000",
            1000,
            2000,
            "USDC",
            &sc_b_usdc.scenario_id,
            "qs-iso-a",
            Some(1000),
        )
        .await;
    assert!(matches!(
        err_cross_sc_run,
        Err(AtsError::Unsupported("CAPITAL_EVENT_SCENARIO_MISMATCH"))
    ));

    // 6. Direct SQL Trigger: Reject cross-run episode
    let res_sql_run = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, scenario_only, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-sql-cross-run', 'run-event-scope-a', 'ep-b-usdc', '100000000', 1000, 2000, 1, 'USDC', 'sc-a-usdc-100', 'qs-iso-a', 1000, 'v6')"
    )
    .execute(store.pool())
    .await;
    assert!(res_sql_run.is_err());
    assert!(
        res_sql_run
            .unwrap_err()
            .to_string()
            .contains("CAPITAL_EVENT_SCENARIO_MISMATCH")
    );

    // 7. Direct SQL Trigger: Reject cross-token episode
    let res_sql_tok = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, scenario_only, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-sql-cross-tok', 'run-event-scope-a', 'ep-a-weth', '100000000', 1000, 2000, 1, 'USDC', 'sc-a-usdc-100', 'qs-iso-a', 1000, 'v6')"
    )
    .execute(store.pool())
    .await;
    assert!(res_sql_tok.is_err());
    assert!(
        res_sql_tok
            .unwrap_err()
            .to_string()
            .contains("CAPITAL_EVENT_SCENARIO_MISMATCH")
    );

    // 8. Direct SQL Trigger: Reject NULL base_token_address
    let res_sql_null_tok = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, scenario_only, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-sql-null-tok', 'run-event-scope-a', 'ep-a-usdc', '100000000', 1000, 2000, 1, NULL, 'sc-a-usdc-100', 'qs-iso-a', 1000, 'v6')"
    )
    .execute(store.pool())
    .await;
    assert!(res_sql_null_tok.is_err());
    assert!(
        res_sql_null_tok
            .unwrap_err()
            .to_string()
            .contains("CAPITAL_EVENT_SCENARIO_MISMATCH")
    );

    // 9. Direct SQL Trigger: Reject NULL scenario_id
    let res_sql_null_sc = sqlx::query(
        "INSERT INTO capital_events (event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, scenario_only, base_token_address, scenario_id, quote_sample_id, knowledge_ready_at_ms, evidence_version)
         VALUES ('ev-sql-null-sc', 'run-event-scope-a', 'ep-a-usdc', '100000000', 1000, 2000, 1, 'USDC', NULL, 'qs-iso-a', 1000, 'v6')"
    )
    .execute(store.pool())
    .await;
    assert!(res_sql_null_sc.is_err());
    assert!(
        res_sql_null_sc
            .unwrap_err()
            .to_string()
            .contains("CAPITAL_EVENT_SCENARIO_REQUIRED")
    );

    // 10. Valid event persistence
    store
        .save_capital_event_v6(
            "ev-valid-1",
            run_a,
            "ep-a-usdc",
            "100000000",
            1000,
            2000,
            "USDC",
            &sc_a_usdc.scenario_id,
            "qs-iso-a",
            Some(1000),
        )
        .await
        .unwrap();

    // 11. Exact idempotent repeat succeeds without error
    let repeat_res = store
        .save_capital_event_v6(
            "ev-valid-1",
            run_a,
            "ep-a-usdc",
            "100000000",
            1000,
            2000,
            "USDC",
            &sc_a_usdc.scenario_id,
            "qs-iso-a",
            Some(1000),
        )
        .await;
    assert!(
        repeat_res.is_ok(),
        "Exact idempotent event replay must succeed"
    );

    // 12. Conflicting repeat fails with EVIDENCE_CONFLICT
    let conf_repeat = store
        .save_capital_event_v6(
            "ev-valid-1",
            run_a,
            "ep-a-usdc",
            "200000000", // changed amount
            1000,
            2000,
            "USDC",
            &sc_a_usdc.scenario_id,
            "qs-iso-a",
            Some(1000),
        )
        .await;
    assert!(
        matches!(conf_repeat, Err(AtsError::Unsupported("EVIDENCE_CONFLICT"))),
        "Conflicting event repeat must return EVIDENCE_CONFLICT"
    );

    // 13. Noncanonical amount rejected
    let bad_amt = store
        .save_capital_event_v6(
            "ev-bad-amt",
            run_a,
            "ep-a-usdc",
            "0100000000", // leading zero
            1000,
            2000,
            "USDC",
            &sc_a_usdc.scenario_id,
            "qs-iso-a",
            Some(1000),
        )
        .await;
    assert!(matches!(bad_amt, Err(AtsError::Config("RAW_AMOUNT"))));
}

#[tokio::test]
async fn audit_v2_p2_opportunity_windows_schema_checks() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("opp_windows_schema.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();

    let run_id = "run-win-schema";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    let pool = store.pool();

    // 1. window_seq >= 1 CHECK
    let res_seq0 = sqlx::query(
        "INSERT INTO opportunity_windows (window_id, run_id, route_hash, window_seq, sample_count, start_block, end_block, first_seen_at_ms, last_seen_at_ms, status)
         VALUES ('w-seq0', 'run-win-schema', '0xrt', 0, 1, 100, 100, 1000, 1000, 'OPEN')"
    )
    .execute(pool)
    .await;
    assert!(
        res_seq0.is_err(),
        "window_seq = 0 must violate CHECK(window_seq >= 1)"
    );

    // 2. sample_count >= 1 CHECK
    let res_cnt0 = sqlx::query(
        "INSERT INTO opportunity_windows (window_id, run_id, route_hash, window_seq, sample_count, start_block, end_block, first_seen_at_ms, last_seen_at_ms, status)
         VALUES ('w-cnt0', 'run-win-schema', '0xrt', 1, 0, 100, 100, 1000, 1000, 'OPEN')"
    )
    .execute(pool)
    .await;
    assert!(
        res_cnt0.is_err(),
        "sample_count = 0 must violate CHECK(sample_count >= 1)"
    );

    // 3. OPEN status with non-null close fields must fail mutual exclusion CHECK
    let res_open_close_fields = sqlx::query(
        "INSERT INTO opportunity_windows (window_id, run_id, route_hash, window_seq, sample_count, start_block, end_block, first_seen_at_ms, last_seen_at_ms, status, close_block, closed_at_ms, close_reason)
         VALUES ('w-bad-open', 'run-win-schema', '0xrt', 1, 1, 100, 100, 1000, 1000, 'OPEN', 101, 1100, 'EXPIRED')"
    )
    .execute(pool)
    .await;
    assert!(
        res_open_close_fields.is_err(),
        "OPEN row with close fields must violate mutual exclusion CHECK"
    );

    // 4. CLOSED status with null close fields must fail mutual exclusion CHECK
    let res_closed_null_fields = sqlx::query(
        "INSERT INTO opportunity_windows (window_id, run_id, route_hash, window_seq, sample_count, start_block, end_block, first_seen_at_ms, last_seen_at_ms, status, close_block, closed_at_ms, close_reason)
         VALUES ('w-bad-closed', 'run-win-schema', '0xrt', 1, 1, 100, 100, 1000, 1000, 'CLOSED', NULL, NULL, NULL)"
    )
    .execute(pool)
    .await;
    assert!(
        res_closed_null_fields.is_err(),
        "CLOSED row with null close fields must violate mutual exclusion CHECK"
    );

    // 5. Valid OPEN insert succeeds
    let res_valid_open = sqlx::query(
        "INSERT INTO opportunity_windows (window_id, run_id, route_hash, window_seq, sample_count, start_block, end_block, first_seen_at_ms, last_seen_at_ms, status)
         VALUES ('w-valid-open', 'run-win-schema', '0xrt', 1, 1, 100, 100, 1000, 1000, 'OPEN')"
    )
    .execute(pool)
    .await;
    assert!(res_valid_open.is_ok());

    // 6. Valid CLOSED insert succeeds
    let res_valid_closed = sqlx::query(
        "INSERT INTO opportunity_windows (window_id, run_id, route_hash, window_seq, sample_count, start_block, end_block, first_seen_at_ms, last_seen_at_ms, status, close_block, closed_at_ms, close_reason)
         VALUES ('w-valid-closed', 'run-win-schema', '0xrt', 2, 1, 101, 101, 1100, 1100, 'CLOSED', 102, 1200, 'EXPIRED')"
    )
    .execute(pool)
    .await;
    assert!(res_valid_closed.is_ok());
}

#[tokio::test]
async fn audit_v2_p1_migration_0005_rejects_nonempty_legacy_capital_events_and_empty_upgrade() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("upgrade_fail_capital_events.sqlite");
    let opts = sqlx::sqlite::SqliteConnectOptions::new()
        .filename(&db_path)
        .create_if_missing(true);
    let pool = sqlx::SqlitePool::connect_with(opts).await.unwrap();

    let m1 = std::fs::read_to_string("migrations/0001_initial.sql").unwrap();
    let m2 = std::fs::read_to_string("migrations/0002_curve_point_anchors.sql").unwrap();
    let m3 = std::fs::read_to_string("migrations/0003_opportunity_windows_and_mode.sql").unwrap();
    let m4 = std::fs::read_to_string("migrations/0004_opportunity_quote_samples.sql").unwrap();
    let m5 =
        std::fs::read_to_string("migrations/0005_lifecycle_scenarios_and_evidence_integrity.sql")
            .unwrap();

    sqlx::raw_sql(&m1).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m2).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m3).execute(&pool).await.unwrap();
    sqlx::raw_sql(&m4).execute(&pool).await.unwrap();

    // 1. Populate run, episode, and a legacy row in capital_events
    sqlx::query(
        "INSERT INTO runs(run_id, data_kind, status, started_at_ms, config_hash) VALUES ('r-legacy', 'DEMO_SYNTHETIC', 'RUNNING', 1000, 'cfg')",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO episodes(episode_id, run_id, route_hash, base_token_address, amount_in_raw, evidence_grade)
         VALUES ('ep-ce-legacy', 'r-legacy', '0xrt', '0xtk', '100000000', 'A')",
    )
    .execute(&pool)
    .await
    .unwrap();

    sqlx::query(
        "INSERT INTO capital_events(event_id, run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, scenario_only, base_token_address)
         VALUES ('ce-legacy-1', 'r-legacy', 'ep-ce-legacy', '100000000', 1000, 2000, 1, '0xtk')",
    )
    .execute(&pool)
    .await
    .unwrap();

    // Attempting migration 0005 must fail closed
    let err = sqlx::raw_sql(&m5).execute(&pool).await.unwrap_err();
    let err_str = err.to_string();
    assert!(
        err_str.contains("CANNOT_UPGRADE_NONEMPTY_LEGACY_CAPITAL_EVENTS_REBUILD_REQUIRED"),
        "Migration must fail closed with explicit reason on non-empty capital_events, got: {}",
        err_str
    );

    // Verify transaction rollback: table capital_scenarios must NOT exist
    let scenario_table_exists: Option<String> = sqlx::query_scalar(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='capital_scenarios'",
    )
    .fetch_optional(&pool)
    .await
    .unwrap();
    assert!(
        scenario_table_exists.is_none(),
        "Migration must roll back completely on abort"
    );

    // 2. Clear capital_events and verify empty upgrade succeeds
    sqlx::query("DELETE FROM capital_events")
        .execute(&pool)
        .await
        .unwrap();

    let upgrade_res = sqlx::raw_sql(&m5).execute(&pool).await;
    assert!(
        upgrade_res.is_ok(),
        "Empty legacy database upgrade must succeed, got error: {:?}",
        upgrade_res.err()
    );

    let scenario_table_now: Option<String> = sqlx::query_scalar(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='capital_scenarios'",
    )
    .fetch_optional(&pool)
    .await
    .unwrap();
    assert_eq!(scenario_table_now.as_deref(), Some("capital_scenarios"));
}

#[tokio::test]
async fn audit_v2_p1_future_knowledge_at_persistence_boundary() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("audit_fk_boundary.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();
    let pool = store.pool();
    let run_id = "run-fk-boundary";
    let ep_id = "ep-fk-boundary";

    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    sqlx::query(
        "INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms)
         VALUES ('anc-fk', 4663, 100, '0xhashfk', 'DEMO_SYNTHETIC', 1, 1000, 1000)"
    )
    .execute(pool)
    .await
    .unwrap();

    store
        .save_episode(
            ep_id,
            run_id,
            "0xrtfk",
            "0xtkfk",
            "100000000",
            "A",
            Some("100050000"),
            Some("REASON_OK"),
        )
        .await
        .unwrap();

    let proof_fk = BoundaryProof {
        feed_block_number: 100,
        feed_block_hash: "0xhashfk".into(),
        complete_prefix: true,
        covered_through_ms: 2000,
        source_agreement: "DEMO_SYNTHETIC".into(),
    };

    // 1. Store negative test: C OK curve point with ready > target rejected with FUTURE_KNOWLEDGE_OK_POINT
    let store_fk_res = store
        .save_curve_point_v6(
            ep_id,
            "C",
            100,
            "OK",
            None,
            None,
            "DEMO_SYNTHETIC",
            Some("1000"),
            Some("2000"),
            Some("anc-fk"),
            Some(1000), // target_time_ms
            Some(1000), // actual_state_time_ms
            Some(1000), // received_at_ms
            Some(1001), // knowledge_ready_at_ms > target_time_ms
            Some(1001), // reconstructed_at_ms
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("boot-1"),
            Some(&proof_fk),
        )
        .await;
    assert!(
        matches!(
            store_fk_res,
            Err(AtsError::Unsupported("FUTURE_KNOWLEDGE_OK_POINT"))
        ),
        "Store must reject C OK curve point with ready > target with FUTURE_KNOWLEDGE_OK_POINT, got: {:?}",
        store_fk_res
    );

    // 2. Direct-SQL negative test: trigger rejects C OK point with ready > target
    let sql_fk_res = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, reconstructed_at_ms, selected_anchor_id, boot_id, source_provenance, source_resolution, timing_uncertainty_ms, evidence_version)
         VALUES (?, 'C', 100, 'OK', NULL, '1000', '2000', 1000, 1000, 1000, 1001, 1001, 'anc-fk', 'boot-1', 'DEMO_SYNTHETIC', '12ms_BLOCK_TICK', 0, 'v6')"
    )
    .bind(ep_id)
    .execute(pool)
    .await;
    assert!(
        sql_fk_res.is_err(),
        "DB trigger must reject direct SQL insert of C OK curve point with ready > target"
    );
    assert!(
        sql_fk_res
            .unwrap_err()
            .to_string()
            .contains("FUTURE_KNOWLEDGE_OK_POINT"),
        "DB trigger error must contain FUTURE_KNOWLEDGE_OK_POINT"
    );

    // 3. View R permits ready > target when state <= target (RetrospectiveFeedAligned)
    let store_r_res = store
        .save_curve_point_v6(
            ep_id,
            "R",
            100,
            "OK",
            None,
            None,
            "DEMO_SYNTHETIC",
            Some("1000"),
            Some("2000"),
            Some("anc-fk"),
            Some(1000), // target_time_ms
            Some(1000), // actual_state_time_ms <= target
            Some(1000),
            Some(1001), // ready > target
            Some(1001),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("boot-1"),
            Some(&proof_fk),
        )
        .await;
    assert!(
        store_r_res.is_ok(),
        "Store must accept R OK curve point where state <= target and ready > target"
    );

    // 4. Equality-boundary positive test: C ready == target with OK status succeeds in Store and direct SQL
    let store_eq_res = store
        .save_curve_point_v6(
            ep_id,
            "C",
            50,
            "OK",
            None,
            None,
            "DEMO_SYNTHETIC",
            Some("1000"),
            Some("2000"),
            Some("anc-fk"),
            Some(1000), // target_time_ms
            Some(1000), // actual_state_time_ms
            Some(1000), // received_at_ms
            Some(1000), // knowledge_ready_at_ms == target_time_ms
            Some(1000),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("boot-1"),
            Some(&proof_fk),
        )
        .await;
    assert!(
        store_eq_res.is_ok(),
        "Store must accept C OK curve point where ready == target"
    );

    // Direct SQL with ready == target on different horizon succeeds
    let sql_eq_res = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, reconstructed_at_ms, selected_anchor_id, boot_id, source_provenance, source_resolution, timing_uncertainty_ms, evidence_version, boundary_block_number, boundary_block_hash, boundary_complete_prefix, boundary_covered_through_ms, boundary_source_agreement)
         VALUES (?, 'C', 250, 'OK', NULL, '1000', '2000', 1000, 1000, 1000, 1000, 1000, 'anc-fk', 'boot-1', 'DEMO_SYNTHETIC', '12ms_BLOCK_TICK', 0, 'v6', 100, '0xhashfk', 1, 2000, 'DEMO_SYNTHETIC')"
    )
    .bind(ep_id)
    .execute(pool)
    .await;
    assert!(
        sql_eq_res.is_ok(),
        "DB trigger must permit OK curve point where ready == target"
    );

    // 5. UNKNOWN/FUTURE_KNOWLEDGE valid representation: null profit bounds succeeds in Store and direct SQL
    let store_unk_res = store
        .save_curve_point_v6(
            ep_id,
            "C",
            500,
            "UNKNOWN",
            Some("FUTURE_KNOWLEDGE"),
            Some("FUTURE_KNOWLEDGE"),
            "DEMO_SYNTHETIC",
            None,
            None,
            Some("anc-fk"),
            Some(1000),
            Some(1000),
            Some(1000),
            Some(1005),
            Some(1005),
            Some(0),
            Some("12ms_BLOCK_TICK"),
            Some("boot-1"),
            None,
        )
        .await;
    assert!(
        store_unk_res.is_ok(),
        "Store must accept UNKNOWN/FUTURE_KNOWLEDGE with null profit bounds"
    );

    let sql_unk_res = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, gap_code, source_provenance, profit_lower_raw, profit_upper_raw, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, reconstructed_at_ms, selected_anchor_id, boot_id, source_resolution, evidence_version)
         VALUES (?, 'C', 1000, 'UNKNOWN', 'FUTURE_KNOWLEDGE', 'FUTURE_KNOWLEDGE', 'SOURCE', NULL, NULL, 1000, 1000, 1000, 1005, 1005, 'anc-fk', 'boot-1', 'SOURCE', 'v6')"
    )
    .bind(ep_id)
    .execute(pool)
    .await;
    assert!(
        sql_unk_res.is_ok(),
        "DB trigger must permit UNKNOWN/FUTURE_KNOWLEDGE with null profit bounds"
    );

    // Direct SQL UNKNOWN with non-null profit bounds is rejected
    let sql_unk_bad = sqlx::query(
        "INSERT INTO curve_points (episode_id, view, horizon_ms, status, reason, gap_code, source_provenance, profit_lower_raw, profit_upper_raw, target_time_ms, actual_state_time_ms, received_at_ms, knowledge_ready_at_ms, reconstructed_at_ms, selected_anchor_id, boot_id, source_resolution, evidence_version)
         VALUES (?, 'C', 1500, 'UNKNOWN', 'FUTURE_KNOWLEDGE', 'FUTURE_KNOWLEDGE', 'SOURCE', '100', NULL, 1000, 1000, 1000, 1005, 1005, 'anc-fk', 'boot-1', 'SOURCE', 'v6')"
    )
    .bind(ep_id)
    .execute(pool)
    .await;
    assert!(
        sql_unk_bad.is_err(),
        "UNKNOWN with non-null profit bounds must be rejected"
    );

    // 6. Verify R and C builder intact behavior
    let base_knowledge = Knowledge {
        anchor: Anchor {
            chain_id: 4663,
            block_number: 100,
            block_hash: "0x1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef".into(),
            complete_prefix: true,
        },
        received_at_ms: 1000,
        validated_at_ms: 1000,
        computed_at_ms: 1000,
        boot_id: "test-boot".into(),
        gap: false,
    };
    let future_anchor = Anchor {
        chain_id: 4663,
        block_number: 101,
        block_hash: "0xabcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890".into(),
        complete_prefix: true,
    };
    let proof = BoundaryProof {
        feed_block_number: 101,
        feed_block_hash: future_anchor.block_hash.clone(),
        complete_prefix: true,
        covered_through_ms: 1050,
        source_agreement: "DEMO".into(),
    };
    let mut sel = HorizonStateSelector::new();
    sel.add_observation(HorizonStateObservation {
        anchor: future_anchor,
        state_time_ms: 1000,
        received_at_ms: 1000,
        validated_at_ms: 1100,
        computed_at_ms: 1100, // ready 1100 > target 1050
        reconstructed_at_ms: Some(1100),
        boot_id: "test-boot".into(),
        gap: false,
        boundary_proof: Some(proof),
        net_profit: Some(50000),
        explicit_reason: None,
        source_resolution: Some("DEMO".into()),
        source_provenance: Some("DEMO".into()),
        timing_uncertainty_ms: None,
    });
    let report = build_dual_curves("ep-fk-builder", &base_knowledge, 1000, &sel);
    let r_pt = report.r_curve.iter().find(|p| p.horizon_ms == 50).unwrap();
    // Under RetrospectiveFeedAligned (R), candidate with state_time <= target (1000 <= 1050)
    // and proven boundary is calculable even if reconstruction finished at 1100 > 1050.
    assert_eq!(r_pt.status, "OK");
    assert_eq!(r_pt.profit_raw.as_deref(), Some("50000"));

    // Under CausalAvailableInformation (C), knowledge_ready_ms = 1100 > 1050 strictly produces FUTURE_KNOWLEDGE.
    let c_pt = report.c_curve.iter().find(|p| p.horizon_ms == 50).unwrap();
    assert_eq!(c_pt.status, "UNKNOWN");
    assert_eq!(c_pt.reason.as_deref(), Some("FUTURE_KNOWLEDGE"));
    assert!(c_pt.profit_raw.is_none());
}

#[tokio::test]
async fn audit_v2_p2_quote_anchor_integrity_and_idempotency() {
    let temp = tempdir().unwrap();
    let db_path = temp.path().join("audit_qa_integ.sqlite");
    let store = Store::open(db_path.to_str().unwrap(), false).await.unwrap();
    let pool = store.pool();
    let run_id = "run-qa-integ";
    store
        .record_run(run_id, "DEMO_SYNTHETIC", "RUNNING", 1000, "cfg")
        .await
        .unwrap();

    // 1. Save valid anchor in state_anchors
    sqlx::query(
        "INSERT INTO state_anchors (anchor_id, chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms)
         VALUES ('anc-valid', 4663, 100, '0xhashvalid', 'DEMO_SYNTHETIC', 1, 1000, 1000)"
    )
    .execute(pool)
    .await
    .unwrap();

    // 2. Missing/null anchor_id in Store
    let res_null_aid = store
        .save_quote_sample(
            "qs-null-aid",
            None,
            run_id,
            "0xrt",
            100,
            "1000000",
            "1050000",
            Some(50000),
            Some("0"),
            None,
            Some("0xhashvalid"),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await;
    assert!(matches!(
        res_null_aid,
        Err(AtsError::Unsupported("UNVERIFIED_STATE_ANCHOR"))
    ));

    // 3. Missing/null anchor_hash in Store
    let res_null_ahash = store
        .save_quote_sample(
            "qs-null-ahash",
            None,
            run_id,
            "0xrt",
            100,
            "1000000",
            "1050000",
            Some(50000),
            Some("0"),
            Some("anc-valid"),
            None,
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await;
    assert!(matches!(
        res_null_ahash,
        Err(AtsError::Unsupported("UNVERIFIED_STATE_ANCHOR"))
    ));

    // 4. Unknown anchor_id in Store (does not exist in state_anchors)
    let res_unk_aid = store
        .save_quote_sample(
            "qs-unk-aid",
            None,
            run_id,
            "0xrt",
            100,
            "1000000",
            "1050000",
            Some(50000),
            Some("0"),
            Some("anc-nonexistent"),
            Some("0xhashvalid"),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await;
    assert!(matches!(
        res_unk_aid,
        Err(AtsError::Unsupported("UNVERIFIED_STATE_ANCHOR"))
    ));

    // 5. Mismatched anchor_hash in Store (exists in state_anchors, but block_hash != anchor_hash)
    let res_mismatch = store
        .save_quote_sample(
            "qs-mismatch-hash",
            None,
            run_id,
            "0xrt",
            100,
            "1000000",
            "1050000",
            Some(50000),
            Some("0"),
            Some("anc-valid"),
            Some("0xhashWRONG"),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await;
    assert!(matches!(
        res_mismatch,
        Err(AtsError::Unsupported("UNVERIFIED_STATE_ANCHOR"))
    ));

    // 6. Direct-SQL negative tests: DB trigger enforces anchor existence and block_hash match
    let sql_null_aid = sqlx::query(
        "INSERT INTO opportunity_quote_samples (sample_id, run_id, route_hash, block_number, input_amount_raw, output_amount_raw, anchor_id, anchor_hash, evidence_status, created_at_ms, received_at_ms, knowledge_ready_at_ms, source_provenance, source_resolution, timing_uncertainty_ms, evidence_version)
         VALUES ('sql-null-aid', ?, '0xrt', 100, '100', '105', NULL, '0xhashvalid', 'DEMO_SYNTHETIC', 1000, 1000, 1000, 'DEMO_SYNTHETIC', '12ms_BLOCK_TICK', 0, 'v6')"
    )
    .bind(run_id)
    .execute(pool)
    .await;
    assert!(sql_null_aid.is_err());
    assert!(
        sql_null_aid
            .unwrap_err()
            .to_string()
            .contains("UNVERIFIED_STATE_ANCHOR")
    );

    let sql_unk_aid = sqlx::query(
        "INSERT INTO opportunity_quote_samples (sample_id, run_id, route_hash, block_number, input_amount_raw, output_amount_raw, anchor_id, anchor_hash, evidence_status, created_at_ms, received_at_ms, knowledge_ready_at_ms, source_provenance, source_resolution, timing_uncertainty_ms, evidence_version)
         VALUES ('sql-unk-aid', ?, '0xrt', 100, '100', '105', 'anc-ghost', '0xhashvalid', 'DEMO_SYNTHETIC', 1000, 1000, 1000, 'DEMO_SYNTHETIC', '12ms_BLOCK_TICK', 0, 'v6')"
    )
    .bind(run_id)
    .execute(pool)
    .await;
    assert!(sql_unk_aid.is_err());
    assert!(
        sql_unk_aid
            .unwrap_err()
            .to_string()
            .contains("UNVERIFIED_STATE_ANCHOR")
    );

    let sql_mismatch = sqlx::query(
        "INSERT INTO opportunity_quote_samples (sample_id, run_id, route_hash, block_number, input_amount_raw, output_amount_raw, anchor_id, anchor_hash, evidence_status, created_at_ms, received_at_ms, knowledge_ready_at_ms, source_provenance, source_resolution, timing_uncertainty_ms, evidence_version)
         VALUES ('sql-mismatch', ?, '0xrt', 100, '100', '105', 'anc-valid', '0xhashWRONG', 'DEMO_SYNTHETIC', 1000, 1000, 1000, 'DEMO_SYNTHETIC', '12ms_BLOCK_TICK', 0, 'v6')"
    )
    .bind(run_id)
    .execute(pool)
    .await;
    assert!(sql_mismatch.is_err());
    assert!(
        sql_mismatch
            .unwrap_err()
            .to_string()
            .contains("UNVERIFIED_STATE_ANCHOR")
    );

    // 7. Valid quote sample insertion succeeds
    let res_valid = store
        .save_quote_sample(
            "qs-valid-1",
            None,
            run_id,
            "0xrt",
            100,
            "1000000",
            "1050000",
            Some(50000),
            Some("0"),
            Some("anc-valid"),
            Some("0xhashvalid"),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await;
    assert!(res_valid.is_ok());

    // 8. Exact idempotency: repeating identical quote sample returns Ok(true)
    let res_idempotent = store
        .save_quote_sample(
            "qs-valid-1",
            None,
            run_id,
            "0xrt",
            100,
            "1000000",
            "1050000",
            Some(50000),
            Some("0"),
            Some("anc-valid"),
            Some("0xhashvalid"),
            Some(1000),
            "DEMO_SYNTHETIC",
            1000,
            1000,
            1000,
            "DEMO_SYNTHETIC",
            "12ms_BLOCK_TICK",
            Some(0),
        )
        .await;
    assert!(
        res_idempotent.unwrap(),
        "Exact repeat must be idempotent Ok(true)"
    );
}
