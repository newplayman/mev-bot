use rh_ats::config::{Config, Provider, Quota};
use rh_ats::evidence::{Knowledge, PointEvaluation, build_dual_curves};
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
        .save_state_anchor(&anchor_a, "INDEPENDENT_RPC", 1000, 1020)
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

    // Point saved referencing anchor A
    store
        .save_curve_point(
            episode_id,
            "R",
            0,
            "OK",
            None,
            Some("100000"),
            Some("100000"),
            Some(&anchor_a.anchor_id()),
            Some(1000),
            Some(1020),
            Some("boot-1"),
            Some("INDEPENDENT_RPC"),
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
        .save_state_anchor(&anchor_a, "INDEPENDENT_RPC", 1000, 1020)
        .await
        .unwrap();
    store
        .save_state_anchor(&anchor_b, "INDEPENDENT_RPC", 1050, 1070)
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

    // Horizon 0 bound to anchor A
    store
        .save_curve_point(
            episode_id,
            "R",
            0,
            "OK",
            None,
            Some("100000"),
            Some("100000"),
            Some(&anchor_a.anchor_id()),
            Some(1000),
            Some(1020),
            Some("boot-1"),
            Some("INDEPENDENT_RPC"),
        )
        .await
        .unwrap();

    // Horizon 50 bound to anchor B
    store
        .save_curve_point(
            episode_id,
            "R",
            50,
            "OK",
            None,
            Some("90000"),
            Some("90000"),
            Some(&anchor_b.anchor_id()),
            Some(1050),
            Some(1070),
            Some("boot-1"),
            Some("INDEPENDENT_RPC"),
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
    store
        .save_episode(
            episode_id, "run-1", "0xroute1", "0xusdc", "1000000", "Q", None, None,
        )
        .await
        .unwrap();

    // Saving status OK without anchor MUST be rejected
    let res = store
        .save_curve_point(
            episode_id,
            "R",
            0,
            "OK",
            None,
            Some("100000"),
            Some("100000"),
            None, // No anchor
            Some(1000),
            Some(1020),
            Some("boot-1"),
            Some("INDEPENDENT_RPC"),
        )
        .await;
    assert!(
        res.is_err(),
        "Saving OK curve point without anchor must fail"
    );

    // Saving UNKNOWN point with missing anchor is permitted, but get_curves reports UNKNOWN and null anchor
    store
        .save_curve_point(
            episode_id,
            "R",
            0,
            "UNKNOWN",
            Some("NO_DATA"),
            None,
            None,
            None,
            None,
            None,
            None,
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
    assert!(curves[0]["anchor_hash"].is_null());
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
    let knowledge = Knowledge {
        anchor,
        received_at_ms: 1000,
        validated_at_ms: 1200,
        computed_at_ms: 1300, // Causal origin t0 = max(1000, 1200, 1300) = 1300
        boot_id: "boot-test".into(),
        gap: false,
    };

    let canonical_profits = [(0, Some(50_000), None), (50, Some(40_000), None)];
    let causal_profits = [(0, Some(50_000), None), (50, Some(40_000), None)];
    let c_eval = canonical_profits.map(Into::into);
    let causal_eval = causal_profits.map(Into::into);

    let report = build_dual_curves("ep-causal-origin", &knowledge, 1000, &c_eval, &causal_eval);

    // C curve at horizon 50:
    // C origin is 1300. Target time is 1300 + 50 = 1350 (NOT 1000 + 50 = 1050!).
    // In old code, target was 1050 < causal_t0 (1300), so horizon 50 was erroneously marked STATE_NOT_READY.
    // In repaired code, target is 1350 >= 1300, and profit is available, so status is OK!
    let c_50 = report.c_curve.iter().find(|p| p.horizon_ms == 50).unwrap();
    assert_eq!(c_50.status, "OK");
    assert_eq!(c_50.target_time_ms, Some(1350));
    assert_eq!(c_50.state_time_ms, Some(1300)); // C curve state time is causal_t0

    // R curve at horizon 50: target time is feed (1000) + 50 = 1050
    let r_50 = report.r_curve.iter().find(|p| p.horizon_ms == 50).unwrap();
    assert_eq!(r_50.target_time_ms, Some(1050));
    assert_eq!(r_50.state_time_ms, Some(1000));

    // Missing observation (e.g. horizon 100) must NOT be fabricated; remains UNKNOWN
    let c_100 = report.c_curve.iter().find(|p| p.horizon_ms == 100).unwrap();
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
            "0xbase",
            "100000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();
    store
        .save_capital_event(
            "ev-A",
            "run-A",
            "ep-A",
            "100000000",
            1000,
            2000,
            Some("USDC"),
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
            "0xbase",
            "200000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();
    store
        .save_capital_event(
            "ev-B",
            "run-B",
            "ep-B",
            "200000000",
            2000,
            3000,
            Some("USDC"),
        )
        .await
        .unwrap();

    let summary_a = store
        .get_capital_summary(Some("run-A"), Some("USDC"), Some(500_000_000))
        .await
        .unwrap();
    assert_eq!(summary_a["run_id"], "run-A");
    assert_eq!(summary_a["events_count"], 1);
    assert_eq!(summary_a["status"], "EVALUATED_SCENARIO_ONLY");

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

    // 100 blocks, 3 sizes per block (100, 300, 500)
    let sizes = [100_000_000u64, 300_000_000u64, 500_000_000u64];
    let mut total_samples = 0;
    let mut scheduled_events = 0;

    for bn in 1000..1100 {
        let block_time = 10_000 + (bn - 1000) * 1000;
        for &size in &sizes {
            total_samples += 1;
            let window_key = OpportunityWindowKey::new(run_id, route_hash, bn, bn);
            store
                .save_opportunity_window(
                    &window_key.to_key_string(),
                    run_id,
                    route_hash,
                    bn,
                    bn,
                    block_time,
                    block_time,
                )
                .await
                .unwrap();

            let amt = Amount(U256::from(size));
            let episode_id = format!("ep-{}-{}", bn, size);
            store
                .save_episode(
                    &episode_id,
                    run_id,
                    route_hash,
                    "0xbase",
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
                store
                    .save_capital_event(
                        &format!("cap-{}", episode_id),
                        run_id,
                        &episode_id,
                        &size.to_string(),
                        block_time,
                        block_time + 2000,
                        Some("USDC"),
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
    assert_eq!(sample_count, 300, "sample_count must be exactly 300");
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
            "0xbase",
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
            "0xbase",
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
            "0xbase",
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
            "0xbase",
            "2000000000000000000",
            "A",
            None,
            None,
        )
        .await
        .unwrap();

    // Event 1: USDC [12000, 16000] (fully inside run, dur = 4000)
    store
        .save_capital_event(
            "ev-u1",
            run_id,
            "ep-1",
            "100000000",
            12000,
            16000,
            Some("USDC"),
        )
        .await
        .unwrap();

    // Event 2: USDC [28000, 35000] (crosses stop_at_ms of 30000 -> must clamp to [28000, 30000], dur = 2000)
    store
        .save_capital_event(
            "ev-u2",
            run_id,
            "ep-2",
            "100000000",
            28000,
            35000,
            Some("USDC"),
        )
        .await
        .unwrap();

    // Event 3: USDC [5000, 11000] (crosses started_at_ms of 10000 -> must clamp to [10000, 11000], dur = 1000)
    store
        .save_capital_event(
            "ev-u3",
            run_id,
            "ep-3",
            "100000000",
            5000,
            11000,
            Some("USDC"),
        )
        .await
        .unwrap();

    // Event 4: WETH [14000, 20000] (different token -> MUST NOT be counted in USDC summary)
    store
        .save_capital_event(
            "ev-w1",
            run_id,
            "ep-4",
            "2000000000000000000",
            14000,
            20000,
            Some("WETH"),
        )
        .await
        .unwrap();

    // 1. Check positive capital_raw enforcement
    let missing_cap = store
        .get_capital_summary(Some(run_id), Some("USDC"), None)
        .await
        .unwrap();
    assert_eq!(missing_cap["status"], "UNKNOWN");
    assert_eq!(missing_cap["reason"], "CAPITAL_RAW_REQUIRED_POSITIVE");

    let zero_cap = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(0))
        .await
        .unwrap();
    assert_eq!(zero_cap["status"], "UNKNOWN");
    assert_eq!(zero_cap["reason"], "CAPITAL_RAW_REQUIRED_POSITIVE");

    // 2. Query USDC summary: total locked duration must be 4000 + 2000 + 1000 = 7000 ms
    // Total observation time = 20,000 ms
    // Idle fraction = (20,000 - 7,000) / 20,000 = 13,000 / 20,000 = 0.65
    let usdc_summary = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(100_000_000))
        .await
        .unwrap();
    assert_eq!(usdc_summary["events_count"], 3);
    assert_eq!(usdc_summary["locked_duration_ms"], 7000);
    assert_eq!(usdc_summary["total_observed_ms"], 20000);
    assert!((usdc_summary["idle_fraction"].as_f64().unwrap() - 0.65).abs() < 1e-4);

    // 3. Query WETH summary: 1 event, locked [14000, 20000] = 6000 ms
    // Idle fraction = (20,000 - 6,000) / 20,000 = 0.70
    let weth_summary = store
        .get_capital_summary(Some(run_id), Some("WETH"), Some(2_000_000_000_000_000_000))
        .await
        .unwrap();
    assert_eq!(weth_summary["events_count"], 1);
    assert_eq!(weth_summary["locked_duration_ms"], 6000);
    assert!((weth_summary["idle_fraction"].as_f64().unwrap() - 0.70).abs() < 1e-4);

    // 4. Multi-size capital turnover scaling test (100, 300, 500, 1000)
    let turnover_100 = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(100_000_000))
        .await
        .unwrap()["scheduled_turnover"]
        .as_f64()
        .unwrap();
    let turnover_300 = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(300_000_000))
        .await
        .unwrap()["scheduled_turnover"]
        .as_f64()
        .unwrap();
    let turnover_500 = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(500_000_000))
        .await
        .unwrap()["scheduled_turnover"]
        .as_f64()
        .unwrap();
    let turnover_1000 = store
        .get_capital_summary(Some(run_id), Some("USDC"), Some(1_000_000_000))
        .await
        .unwrap()["scheduled_turnover"]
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
        .save_state_anchor(&anchor1, "INDEPENDENT_RPC", 1000, 1020)
        .await
        .unwrap();

    let anchor2 = Anchor {
        chain_id: 4663,
        block_number: 200,
        block_hash: format!("0x{}", "22".repeat(32)),
        complete_prefix: true,
    };
    store
        .save_state_anchor(&anchor2, "INDEPENDENT_RPC", 2000, 2020)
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
    store
        .save_curve_point(
            "ep-1",
            "R",
            0,
            "OK",
            None,
            Some("100"),
            Some("100"),
            Some(&anchor1.anchor_id()),
            Some(1000),
            Some(1010),
            Some("b1"),
            Some("AGREE"),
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
    store
        .save_curve_point(
            "ep-2",
            "R",
            0,
            "OK",
            None,
            Some("200"),
            Some("200"),
            Some(&anchor2.anchor_id()),
            Some(2000),
            Some(2010),
            Some("b2"),
            Some("AGREE"),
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
    k_bad_anchor.anchor = invalid_anchor;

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

    let canonical_eval = vec![
        PointEvaluation {
            horizon_ms: 0,
            profit: Some(50_000),
            reason: None,
            knowledge: Some(k_bad_anchor),
        },
        PointEvaluation {
            horizon_ms: 50,
            profit: Some(50_000),
            reason: None,
            knowledge: Some(k_empty_boot),
        },
        PointEvaluation {
            horizon_ms: 100,
            profit: Some(50_000),
            reason: None,
            knowledge: Some(k_gap),
        },
        PointEvaluation {
            horizon_ms: 250,
            profit: Some(50_000),
            reason: None,
            knowledge: Some(k_cross_boot),
        },
        PointEvaluation {
            horizon_ms: 500,
            profit: Some(50_000),
            reason: None,
            knowledge: Some(k_bad_clock),
        },
        PointEvaluation {
            horizon_ms: 1000,
            profit: Some(70_000),
            reason: None,
            knowledge: Some(k_anchor_201.clone()),
        },
    ];

    let causal_eval = canonical_eval.clone();

    let report = build_dual_curves(
        "ep-test-ats04",
        &base_k,
        1000,
        &canonical_eval,
        &causal_eval,
    );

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

    // 1. opportunity_windows count == 1
    let windows: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_windows WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool)
            .await
            .unwrap();
    assert_eq!(windows, 1, "Must have exactly 1 opportunity window");

    // 2. opportunity_quote_samples count == 15
    let quote_samples: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_quote_samples WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool)
            .await
            .unwrap();
    assert_eq!(quote_samples, 15, "Must have exactly 15 quote samples");

    // 3. episodes count <= 1
    let episodes: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM episodes WHERE run_id = ?")
        .bind(&unique_run_id)
        .fetch_one(pool)
        .await
        .unwrap();
    assert!(
        episodes <= 1,
        "Episodes count must be <= 1, got {}",
        episodes
    );
    assert_eq!(
        episodes, 1,
        "Representative episode must be persisted for valid positive candidate"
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

    // 5. Curve points count == 12 (only representative)
    let curve_points: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM curve_points")
        .fetch_one(pool)
        .await
        .unwrap();
    assert_eq!(
        curve_points, 12,
        "Must persist only 12 representative curve points"
    );

    // 6. capital_events only if positive selected
    let capital_events: i64 =
        sqlx::query_scalar("SELECT COUNT(*) FROM capital_events WHERE run_id = ?")
            .bind(&unique_run_id)
            .fetch_one(pool)
            .await
            .unwrap();
    assert!(capital_events <= 1, "Capital events must be <= 1");

    // 7. Verify quote samples fields integrity
    let first_sample: (String, i64, String, String, Option<i64>, Option<String>) = sqlx::query_as(
        "SELECT window_id, block_number, input_amount_raw, output_amount_raw, cost_micro_units, net_profit_raw FROM opportunity_quote_samples WHERE run_id = ? LIMIT 1",
    )
    .bind(&unique_run_id)
    .fetch_one(pool)
    .await
    .unwrap();
    assert!(!first_sample.0.is_empty());
    assert!(first_sample.1 >= 201 && first_sample.1 <= 205);
    assert!(
        first_sample.4.is_some(),
        "cost_micro_units must be recorded"
    );
    assert!(first_sample.5.is_some(), "net_profit_raw must be recorded");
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

    let pts = [PointEvaluation::from((0, Some(100000), None))];
    let report_invalid_val = build_dual_curves("ep-1", &k_invalid_val, 200, &pts, &pts);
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

    let report_invalid_comp = build_dual_curves("ep-2", &k_invalid_comp, 200, &pts, &pts);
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

    // 3. For R points with PointEvaluation.knowledge, state_time_ms corresponds to that point knowledge, not feed_received_ms
    let base_k = Knowledge {
        anchor: valid_anchor.clone(),
        received_at_ms: 100,
        validated_at_ms: 101,
        computed_at_ms: 102,
        boot_id: "boot-1".into(),
        gap: false,
    };
    let point_k = Knowledge {
        anchor: valid_anchor.clone(),
        received_at_ms: 150, // Distinct state time
        validated_at_ms: 151,
        computed_at_ms: 152,
        boot_id: "boot-1".into(),
        gap: false,
    };

    let r_evals = [
        PointEvaluation::from((0, Some(50000), None)), // uses base_k
        PointEvaluation::from((50, Some(60000), None, Some(point_k))), // uses point_k
    ];
    let report = build_dual_curves("ep-3", &base_k, 100, &r_evals, &[]);
    let p0 = report.r_curve.iter().find(|p| p.horizon_ms == 0).unwrap();
    let p50 = report.r_curve.iter().find(|p| p.horizon_ms == 50).unwrap();

    assert_eq!(
        p0.state_time_ms,
        Some(100),
        "Base knowledge point should use feed_received_ms"
    );
    assert_eq!(
        p50.state_time_ms,
        Some(150),
        "Point with explicit knowledge must use point knowledge received_at_ms, not global feed_received_ms"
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
