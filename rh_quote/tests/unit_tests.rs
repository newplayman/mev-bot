use rh_core::amm_state::PoolState;
use rh_core::types::{format_address, parse_address, PoolId, Venue};
use rh_fastpath::tickmath::get_sqrt_ratio_at_tick;
use rh_quote::*;
use ruint::aliases::U256;
use std::collections::{BTreeMap, HashMap};

#[allow(clippy::too_many_arguments)]
fn make_pool_state(
    pool: PoolId,
    venue: Venue,
    pair: ([u8; 20], [u8; 20]),
    reserve0: Option<U256>,
    reserve1: Option<U256>,
    sqrt_price_x96: Option<U256>,
    tick: Option<i32>,
    liquidity: Option<U256>,
) -> PoolState {
    PoolState {
        pool,
        venue,
        pair,
        price: 1.0,
        block_number: 100,
        tx_hash: None,
        log_index: None,
        updated_local_monotonic_ns: 0,
        updated_wall_utc: 0.0,
        reserve0,
        reserve1,
        sqrt_price_x96,
        liquidity,
        tick,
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

const TOK_QUOTE_STR: &str = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"; // USDG
const TOK_BASE_STR: &str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"; // WETH

#[test]
fn test_direction_constant() {
    assert_eq!(DIRECTION_QUOTE_ON_CHEAP_FIRST, 1);
}

#[test]
fn test_clamp_tick_window() {
    let (min_t, max_t) = clamp_tick_window(-1000000, 1000000, 60);
    assert_eq!(min_t, -887220); // -887272 aligned to 60
    assert_eq!(max_t, 887220);

    let (min_t2, max_t2) = clamp_tick_window(-500, 500, 10);
    assert_eq!(min_t2, -500);
    assert_eq!(max_t2, 500);
}

#[test]
fn test_prescreen_margin_usd() {
    // sz <= 0 or None -> m_abs
    assert_eq!(prescreen_margin_usd(None, 0.02, 5.0), 0.02);
    assert_eq!(prescreen_margin_usd(Some(0.0), 0.02, 5.0), 0.02);
    assert_eq!(prescreen_margin_usd(Some(-10.0), 0.02, 5.0), 0.02);

    // sz = 1000.0, 5 bps = 0.0005 * 1000 = 0.50 > 0.02
    assert_eq!(prescreen_margin_usd(Some(1000.0), 0.02, 5.0), 0.50);
}

#[test]
fn test_prescreen_drop_bucket() {
    assert_eq!(
        prescreen_drop_bucket("UNSUPPORTED_V2_FACTORY:cheap:0x123"),
        "unsupported_factory"
    );
    assert_eq!(
        prescreen_drop_bucket("HOLDOUT:UNSUPPORTED_V2_FACTORY:cheap:0x123"),
        "unsupported_factory"
    );
    assert_eq!(
        prescreen_drop_bucket("UNSUPPORTED_V3_VARIANT:cheap:0x456"),
        "unsupported_v3_variant"
    );
    assert_eq!(
        prescreen_drop_bucket("V4_HOOKS_NONZERO:cheap"),
        "hooked"
    );
    assert_eq!(prescreen_drop_bucket("HOOKED_V4_POLICY_DROP"), "hooked");
    assert_eq!(
        prescreen_drop_bucket("LOCAL_NET_BELOW_THRESHOLD:net=-1<thr=0-margin=0.02"),
        "local_net"
    );
}

#[test]
fn test_partial_grid_reason() {
    let mut grid = BTreeMap::new();
    assert_eq!(partial_grid_reason(&grid), None);

    // Direction pruned by mid is skipped
    grid.insert(
        (1u8, U256::from(100)),
        GridEval {
            gross: None,
            leg1_out: None,
            leg2_out: None,
            reason: "DIRECTION_PRUNED_BY_MID".to_string(),
        },
    );
    assert_eq!(partial_grid_reason(&grid), None);

    // Real infeasible is skipped
    grid.insert(
        (1u8, U256::from(200)),
        GridEval {
            gross: None,
            leg1_out: None,
            leg2_out: None,
            reason: "NO_PROGRESS_INSUFFICIENT_LIQUIDITY".to_string(),
        },
    );
    assert_eq!(partial_grid_reason(&grid), None);

    // Local-only failure reported
    grid.insert(
        (1u8, U256::from(300)),
        GridEval {
            gross: None,
            leg1_out: None,
            leg2_out: None,
            reason: "STATE_RANGE_INCOMPLETE".to_string(),
        },
    );
    assert_eq!(
        partial_grid_reason(&grid),
        Some("(1, 300):STATE_RANGE_INCOMPLETE".to_string())
    );
}

#[test]
fn test_search_optimal_size_finds_peak_of_concave_profit() {
    // profit(x) = -(x - 4000)^2 // 1000 + 50000 (peak at 4000)
    let profit_fn = |x: U256| -> Option<SignedU256> {
        let xi = x.as_limbs()[0] as i64;
        let diff = xi - 4000;
        let p = (-(diff * diff)).div_euclid(1000) + 50000;
        Some(SignedU256::from_i128(p as i128))
    };

    let (best_x, best_p, evals) = search_optimal_size(
        profit_fn,
        U256::from(1),
        U256::from(10000),
        U256::from(1),
        60,
    );
    let best_x_val = best_x.as_limbs()[0] as i64;
    println!("best_x: {}, best_p: {:?}, evals: {}", best_x, best_p, evals);
    assert!((best_x_val - 4000).abs() <= 5);
    assert!(best_p > SignedU256::ZERO);
    assert!(evals <= 60);
}

#[test]
fn test_search_optimal_size_handles_infeasible_region() {
    let profit_fn = |x: U256| -> Option<SignedU256> {
        let xi = x.as_limbs()[0] as i64;
        if xi > 3000 {
            return None;
        }
        let diff = xi - 2000;
        let p = -(diff * diff) / 500 + 10000;
        Some(SignedU256::from_i128(p as i128))
    };

    let (best_x, best_p, evals) = search_optimal_size(
        profit_fn,
        U256::from(1),
        U256::from(10000),
        U256::from(1),
        80,
    );
    assert!(best_x <= U256::from(3000));
    assert!(best_p > SignedU256::ZERO);
    assert!(evals <= 80);
}

#[test]
fn test_search_optimal_size_all_infeasible_reports_sentinel() {
    let profit_fn = |_x: U256| -> Option<SignedU256> { None };

    let (_best_x, best_p, evals) = search_optimal_size(
        profit_fn,
        U256::from(1),
        U256::from(1000),
        U256::from(1),
        20,
    );
    assert_eq!(
        best_p,
        SignedU256 {
            is_neg: true,
            mag: U256::from(1)
        }
    );
    assert_eq!(evals, 1);
}

#[test]
fn test_two_leg_v2_to_v3_ok() {
    let tok_quote = parse_address(TOK_QUOTE_STR).unwrap();
    let tok_base = parse_address(TOK_BASE_STR).unwrap();

    let pool_v2_addr = parse_address("0x1111111111111111111111111111111111111111").unwrap();
    let pool_v3_addr = parse_address("0x2222222222222222222222222222222222222222").unwrap();

    let mut pool_v2 = PoolQuoteMeta::new(
        PoolId::Address(pool_v2_addr),
        tok_quote,
        tok_base,
        Some(30),
        false,
        false,
    );
    pool_v2.factory = Some(parse_address("0x0000000000000000000000000000000000000001").unwrap());

    let mut pool_v3 = PoolQuoteMeta::new(
        PoolId::Address(pool_v3_addr),
        tok_base,
        tok_quote,
        Some(3000),
        true,
        false,
    );
    pool_v3.tick_spacing = Some(60);

    let state_v2 = make_pool_state(
        PoolId::Address(pool_v2_addr),
        Venue::V2,
        (tok_quote, tok_base),
        Some(U256::from(10_000_000u64) * U256::from(10u64).pow(U256::from(6))),
        Some(U256::from(4000u64) * U256::from(10u64).pow(U256::from(18))),
        None,
        None,
        None,
    );

    let tick = -80000i32;
    let sqrt_price = get_sqrt_ratio_at_tick(tick).unwrap();
    let state_v3 = make_pool_state(
        PoolId::Address(pool_v3_addr),
        Venue::V3,
        (tok_base, tok_quote),
        None,
        None,
        Some(sqrt_price),
        Some(tick),
        Some(U256::from(5u64) * U256::from(10u64).pow(U256::from(18))),
    );

    let window = LocalTickWindow {
        ticks: BTreeMap::new().into(),
        min_observed_tick: tick - 100_000,
        max_observed_tick: tick + 100_000,
        tick_spacing: 60,
        fee_pips: 3000,
        initialized: true,
        init_reason: "OK".to_string(),
        ..Default::default()
    };

    let mut local_windows = HashMap::new();
    local_windows.insert(format_address(&pool_v3_addr).to_lowercase(), window);

    let clock = MockClock::new(1_000_000, 2_000_000);
    let mut leg_info = None;

    let (res, elapsed) = local_quote_two_leg(
        tok_quote,
        tok_base,
        U256::from(1000u64) * U256::from(10u64).pow(U256::from(6)),
        &pool_v2,
        &pool_v3,
        &state_v2,
        &state_v3,
        &local_windows,
        None,
        6,
        1,
        &mut leg_info,
        false,
        &clock,
    );

    assert!(res.ok, "{}", res.reason);
    assert!(res.leg1_out > U256::ZERO);
    assert!(res.leg2_out > U256::ZERO);
    assert!(elapsed >= 0.0);
}

#[test]
fn test_local_prescreen_estimate_borrowed_equivalence() {
    use rh_core::{MispriceSignal, Venue, WETH_ADDR};
    use rh_quote::types::USDC_ADDR_BYTES;

    let tok_usdc = USDC_ADDR_BYTES;
    let tok_weth = WETH_ADDR;

    let pool_cheap = [0x11; 20];
    let pool_expensive = [0x22; 20];

    let mut meta_cheap = PoolQuoteMeta::new(
        PoolId::Address(pool_cheap),
        tok_usdc,
        tok_weth,
        Some(3000),
        true,
        false,
    );
    meta_cheap.tick_spacing = Some(60);

    let mut meta_expensive = PoolQuoteMeta::new(
        PoolId::Address(pool_expensive),
        tok_usdc,
        tok_weth,
        Some(500),
        true,
        false,
    );
    meta_expensive.tick_spacing = Some(10);

    let tick_c = -80_000i32;
    let tick_e = -80_000i32;
    let sp_c = get_sqrt_ratio_at_tick(tick_c).unwrap();
    let sp_e = get_sqrt_ratio_at_tick(tick_e).unwrap();
    let liq = U256::from(10u64).pow(U256::from(20));

    let state_cheap = make_pool_state(
        PoolId::Address(pool_cheap),
        Venue::V3,
        (tok_usdc, tok_weth),
        None,
        None,
        Some(sp_c),
        Some(tick_c),
        Some(liq),
    );
    let state_expensive = make_pool_state(
        PoolId::Address(pool_expensive),
        Venue::V3,
        (tok_usdc, tok_weth),
        None,
        None,
        Some(sp_e),
        Some(tick_e),
        Some(liq),
    );

    let mut states = HashMap::new();
    states.insert(PoolId::Address(pool_cheap), state_cheap);
    states.insert(PoolId::Address(pool_expensive), state_expensive);

    let mut win_c = LocalTickWindow {
        initialized: true,
        init_reason: "OK".to_string(),
        tick_spacing: 60,
        fee_pips: 3000,
        min_observed_tick: tick_c - 1000,
        max_observed_tick: tick_c + 1000,
        ..Default::default()
    };
    let win_e = LocalTickWindow {
        initialized: true,
        init_reason: "OK".to_string(),
        tick_spacing: 10,
        fee_pips: 500,
        min_observed_tick: tick_e - 1000,
        max_observed_tick: tick_e + 1000,
        ..Default::default()
    };

    let signal = MispriceSignal {
        pair: (tok_usdc, tok_weth),
        pool_cheap: PoolId::Address(pool_cheap),
        pool_expensive: PoolId::Address(pool_expensive),
        price_cheap: 2000.0,
        price_expensive: 2050.0,
        gap_bps: 250.0,
        hurdle_bps: 50.0,
        excess_bps: 200.0,
        fee_cheap_bps: 30.0,
        fee_expensive_bps: 30.0,
        usd_volume_cheap: 100000.0,
        usd_volume_expensive: 100000.0,
        block_number: 100,
        detected_local_monotonic_ns: 1000,
        warmup: false,
    };

    let clock = MockClock::new(100, 200);

    // Case 1: Both windows present and initialized (ticked case)
    let mut map = HashMap::new();
    map.insert(format_address(&pool_cheap).to_lowercase(), win_c.clone());
    map.insert(format_address(&pool_expensive).to_lowercase(), win_e.clone());

    let res_owned = local_prescreen_estimate(
        &signal, &meta_cheap, &meta_expensive, &states, &map,
        Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
        10.0, true, None, false, &clock,
    );
    let res_borrowed = local_prescreen_estimate_borrowed(
        &signal, &meta_cheap, &meta_expensive, &states, Some(&win_c), Some(&win_e),
        Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
        10.0, true, None, false, &clock,
    );

    assert_eq!(res_owned.ok, res_borrowed.ok);
    assert_eq!(res_owned.reason, res_borrowed.reason);
    assert_eq!(res_owned.best_dir, res_borrowed.best_dir);
    assert_eq!(res_owned.best_size, res_borrowed.best_size);
    assert_eq!(res_owned.best_gross, res_borrowed.best_gross);
    assert_eq!(res_owned.grid_evals.len(), res_borrowed.grid_evals.len());

    // Case 2: Unavailable / missing window boundary
    let res_missing_owned = local_prescreen_estimate(
        &signal, &meta_cheap, &meta_expensive, &states, &HashMap::new(),
        Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
        10.0, true, None, false, &clock,
    );
    let res_missing_borrowed = local_prescreen_estimate_borrowed(
        &signal, &meta_cheap, &meta_expensive, &states, None, None,
        Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
        10.0, true, None, false, &clock,
    );
    assert_eq!(res_missing_owned.ok, res_missing_borrowed.ok);
    assert_eq!(res_missing_owned.reason, res_missing_borrowed.reason);
    assert_eq!(res_missing_borrowed.reason, "LOCAL_STATE_NOT_INITIALIZED:cheap:NO_LOCAL_TICK_WINDOW");

    // Case 3: Window uninitialized boundary
    win_c.initialized = false;
    win_c.init_reason = "CORRUPT_TICKS".to_string();
    let mut map_uninit = HashMap::new();
    map_uninit.insert(format_address(&pool_cheap).to_lowercase(), win_c.clone());
    map_uninit.insert(format_address(&pool_expensive).to_lowercase(), win_e.clone());
    let res_uninit_owned = local_prescreen_estimate(
        &signal, &meta_cheap, &meta_expensive, &states, &map_uninit,
        Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
        10.0, true, None, false, &clock,
    );
    let res_uninit_borrowed = local_prescreen_estimate_borrowed(
        &signal, &meta_cheap, &meta_expensive, &states, Some(&win_c), Some(&win_e),
        Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
        10.0, true, None, false, &clock,
    );
    assert_eq!(res_uninit_owned.ok, res_uninit_borrowed.ok);
    assert_eq!(res_uninit_owned.reason, res_uninit_borrowed.reason);
    assert_eq!(res_uninit_borrowed.reason, "LOCAL_STATE_NOT_INITIALIZED:cheap:CORRUPT_TICKS");
}
