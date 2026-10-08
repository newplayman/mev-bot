//! Integration test for Acceptance criteria ① & ②:
//! - Deterministic preference rule unit tests (all 4 tier tie-breaks)
//! - End-to-end replay comparison: All vs Best1 on test fixtures

use rh_core::detect::MispriceSignal;
use rh_core::types::PoolId;
use rh_quote::types::{LocalPrescreenResult, QuoteResult};
use rh_replay::config::{Config, OrdersPerLog};
use rh_replay::pipeline::OrderCandidateInputs;
use rh_replay::replay::run_replay;
use rh_replay::subset_checker::check_best1_subset_decisions_files;
use std::path::PathBuf;
use tempfile::tempdir;

fn mock_pool_state(pool: PoolId) -> rh_core::amm_state::PoolState {
    rh_core::amm_state::PoolState {
        pool,
        venue: rh_core::types::Venue::V2,
        pair: ([0u8; 20], [1u8; 20]),
        price: 1.0,
        block_number: 100,
        tx_hash: None,
        log_index: None,
        updated_local_monotonic_ns: 0,
        updated_wall_utc: 0.0,
        reserve0: None,
        reserve1: None,
        sqrt_price_x96: None,
        liquidity: None,
        tick: None,
        logs_in_block: 0,
        block_to_local_latency_ms: None,
        update_count: 0,
        tx_index: None,
        v4_swap_fee_zfo: None,
        v4_swap_fee_ofz: None,
        reserve_source_tx: None,
        reserve_source_log_index: None,
        reserve_source_block: None,
    }
}

fn mock_candidate(
    pool_cheap_hex: &str,
    pool_expensive_hex: &str,
    dir: u8,
    net_usd: f64,
) -> OrderCandidateInputs {
    let pool_cheap: PoolId = pool_cheap_hex.parse().unwrap();
    let pool_expensive: PoolId = pool_expensive_hex.parse().unwrap();
    let sig = MispriceSignal {
        pool_cheap,
        pool_expensive,
        pair: ([0u8; 20], [1u8; 20]),
        price_cheap: 1.0,
        price_expensive: 1.1,
        gap_bps: 1000.0,
        hurdle_bps: 100.0,
        excess_bps: 900.0,
        fee_cheap_bps: 30.0,
        fee_expensive_bps: 30.0,
        usd_volume_cheap: 100_000.0,
        usd_volume_expensive: 100_000.0,
        block_number: 100,
        detected_local_monotonic_ns: 1000,
        warmup: false,
    };
    let res = LocalPrescreenResult {
        ok: true,
        reason: String::new(),
        latency_ms: 0.0,
        dir1_ok: false,
        dir1_size: None,
        dir1_size_usd: None,
        dir1_amount_out: None,
        dir1_gross: None,
        dir1_gross_usd: None,
        dir1_net_usd: None,
        dir2_ok: false,
        dir2_size: None,
        dir2_size_usd: None,
        dir2_amount_out: None,
        dir2_gross: None,
        dir2_gross_usd: None,
        dir2_net_usd: None,
        best_dir: Some(dir),
        best_size: None,
        best_size_usd: None,
        best_gross: None,
        best_gross_usd: None,
        best_net_usd: Some(net_usd),
        grid_evals: Default::default(),
        grid_net_usd: Default::default(),
        tax_status: String::new(),
        tax_cost_usd: 0.0,
        block_cheap: None,
        block_expensive: None,
        window_last_refresh_block_cheap: None,
        window_last_refresh_block_expensive: None,
        window_age_s_cheap: None,
        window_age_s_expensive: None,
        window_pinned_cheap: None,
        window_pinned_expensive: None,
        grid_leg_info: Default::default(),
        window_n_ticks_cheap: None,
        window_n_ticks_expensive: None,
        partial_grid_reason: None,
        best_quote: None,
    };

    OrderCandidateInputs {
        sig,
        res,
        quote: QuoteResult::default(),
        cached_tax: rh_quote::types::CachedTaxStatus::unknown(),
        eff_hurdle: 100.0,
        eff_excess: 900.0,
        snap_c: mock_pool_state(pool_cheap),
        snap_e: mock_pool_state(pool_expensive),
        st_c_block: 100,
        st_e_block: 100,
        fee_bps_cheap_int: 30,
        fee_bps_expensive_int: 30,
        warmup: false,
        dk: ("c".to_string(), "e".to_string(), 100),
        fp: "fp".to_string(),
        t_after_judge_gates: 1,
        t_after_window_lookup: 2,
        t_after_prescreen: 3,
        t_after_post_gates: 4,
        gate_in_flight_at_estimate: false,
    }
}

#[test]
fn test_tie_breaking_rule_four_tiers() {
    // Tier 1: expected_net desc
    let c1 = mock_candidate("0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222", 1, 10.0);
    let c2 = mock_candidate("0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222", 1, 5.0);
    assert!(c1.is_preferred(&c2), "Higher expected net should win");
    assert!(!c2.is_preferred(&c1));

    // Tier 2: pool_cheap asc (equal net)
    let c_cheap_a = mock_candidate("0x1111111111111111111111111111111111111111", "0x3333333333333333333333333333333333333333", 1, 10.0);
    let c_cheap_b = mock_candidate("0x2222222222222222222222222222222222222222", "0x3333333333333333333333333333333333333333", 1, 10.0);
    assert!(c_cheap_a.is_preferred(&c_cheap_b), "Smaller pool_cheap should win on equal net");
    assert!(!c_cheap_b.is_preferred(&c_cheap_a));

    // Tier 3: pool_expensive asc (equal net, equal pool_cheap)
    let c_exp_a = mock_candidate("0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222", 1, 10.0);
    let c_exp_b = mock_candidate("0x1111111111111111111111111111111111111111", "0x3333333333333333333333333333333333333333", 1, 10.0);
    assert!(c_exp_a.is_preferred(&c_exp_b), "Smaller pool_expensive should win on equal net and cheap");
    assert!(!c_exp_b.is_preferred(&c_exp_a));

    // Tier 4: direction asc (equal net, cheap, exp)
    let c_dir_0 = mock_candidate("0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222", 0, 10.0);
    let c_dir_1 = mock_candidate("0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222", 1, 10.0);
    assert!(c_dir_0.is_preferred(&c_dir_1), "Smaller direction should win on full tie");
    assert!(!c_dir_1.is_preferred(&c_dir_0));
}

#[test]
fn test_replay_subset_on_fixture() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let fixtures_dir = manifest_dir.join("tests").join("fixtures");

    let corpus_path = fixtures_dir.join("test_corpus.jsonl");
    let oracle_path = fixtures_dir.join("test_oracle.jsonl");
    let watchlist_path = fixtures_dir.join("test_watchlist.json");

    let tmp = tempdir().expect("create temp dir");
    let out_dir_all = tmp.path().join("report_all");
    let out_dir_best1 = tmp.path().join("report_best1");
    std::fs::create_dir_all(&out_dir_all).unwrap();
    std::fs::create_dir_all(&out_dir_best1).unwrap();

    let dec_all = out_dir_all.join("decisions.jsonl");
    let dec_best1 = out_dir_best1.join("decisions.jsonl");

    let config_all = Config {
        corpus: corpus_path.clone(),
        oracle: Some(oracle_path.clone()),
        watchlist: watchlist_path.clone(),
        out: out_dir_all.clone(),
        min_pool_usd_volume: 1000.0,
        max_mismatches: 200,
        orders_per_log: OrdersPerLog::All,
        decisions: Some(dec_all.clone()),
        ..Default::default()
    };
    let stats_all = run_replay(&config_all).expect("replay execution all");

    let config_best1 = Config {
        corpus: corpus_path,
        oracle: Some(oracle_path),
        watchlist: watchlist_path,
        out: out_dir_best1.clone(),
        min_pool_usd_volume: 1000.0,
        max_mismatches: 200,
        orders_per_log: OrdersPerLog::Best1,
        decisions: Some(dec_best1.clone()),
        ..Default::default()
    };
    let stats_best1 = run_replay(&config_best1).expect("replay execution best1");

    assert_eq!(stats_all.logs_compared, stats_best1.logs_compared);

    if dec_all.exists() && dec_best1.exists() {
        let report = check_best1_subset_decisions_files(&dec_all, &dec_best1).unwrap();
        report.print_summary();
        assert!(report.is_success());
    }
}
