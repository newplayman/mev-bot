use rh_core::amm_state::PoolState;
use rh_core::types::{format_address, PoolId, Venue};
use rh_core::MispriceSignal;
use rh_fastpath::tickmath::get_sqrt_ratio_at_tick;
use rh_quote::*;
use ruint::aliases::U256;
use std::collections::{BTreeMap, HashMap};
use std::time::Instant;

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
        reserve_source_block: None,
        reserve_source_log_index: None,
    }
}

#[test]
fn bench_borrow_vs_owned_microbenchmark() {
    let tok_usdc = types::USDC_ADDR_BYTES;
    let tok_weth = rh_core::types::WETH_ADDR;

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

    let mut ticks_map = BTreeMap::new();
    for t in (-85_000..=-75_000).step_by(60) {
        ticks_map.insert(t, 1_000_000i128);
    }

    let win_c = LocalTickWindow {
        ticks: ticks_map.into(),
        initialized: true,
        init_reason: "OK".to_string(),
        tick_spacing: 60,
        fee_pips: 3000,
        min_observed_tick: -85_000,
        max_observed_tick: -75_000,
        ..Default::default()
    };
    let win_e = win_c.clone();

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

    let cheap_canon = format_address(&pool_cheap).to_lowercase();
    let exp_canon = format_address(&pool_expensive).to_lowercase();

    let mut lss_windows = HashMap::new();
    lss_windows.insert(cheap_canon.clone(), win_c);
    lss_windows.insert(exp_canon.clone(), win_e);

    const WARMUP_ITERS: usize = 1_000;
    const BENCH_ITERS: usize = 20_000;

    // Warmup
    for _ in 0..WARMUP_ITERS {
        let mut quote_windows = HashMap::new();
        if let Some(we) = lss_windows.get(&cheap_canon) {
            quote_windows.insert(cheap_canon.clone(), we.clone());
        }
        if let Some(we) = lss_windows.get(&exp_canon) {
            quote_windows.insert(exp_canon.clone(), we.clone());
        }
        let _ = local_prescreen_estimate(
            &signal, &meta_cheap, &meta_expensive, &states, &quote_windows,
            Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
            10.0, true, None, false, &clock,
        );

        let wc = lss_windows.get(&cheap_canon);
        let we = lss_windows.get(&exp_canon);
        let _ = local_prescreen_estimate_borrowed(
            &signal, &meta_cheap, &meta_expensive, &states, wc, we,
            Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
            10.0, true, None, false, &clock,
        );
    }

    let mut times_owned = Vec::with_capacity(BENCH_ITERS);
    let mut times_borrowed = Vec::with_capacity(BENCH_ITERS);

    // ABBA pattern
    for i in 0..BENCH_ITERS {
        if i % 2 == 0 {
            let t0 = Instant::now();
            let mut quote_windows = HashMap::new();
            if let Some(we) = lss_windows.get(&cheap_canon) {
                quote_windows.insert(cheap_canon.clone(), we.clone());
            }
            if let Some(we) = lss_windows.get(&exp_canon) {
                quote_windows.insert(exp_canon.clone(), we.clone());
            }
            let _ = local_prescreen_estimate(
                &signal, &meta_cheap, &meta_expensive, &states, &quote_windows,
                Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
                10.0, true, None, false, &clock,
            );
            times_owned.push(t0.elapsed().as_nanos() as u64);

            let t1 = Instant::now();
            let wc = lss_windows.get(&cheap_canon);
            let we = lss_windows.get(&exp_canon);
            let _ = local_prescreen_estimate_borrowed(
                &signal, &meta_cheap, &meta_expensive, &states, wc, we,
                Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
                10.0, true, None, false, &clock,
            );
            times_borrowed.push(t1.elapsed().as_nanos() as u64);
        } else {
            let t1 = Instant::now();
            let wc = lss_windows.get(&cheap_canon);
            let we = lss_windows.get(&exp_canon);
            let _ = local_prescreen_estimate_borrowed(
                &signal, &meta_cheap, &meta_expensive, &states, wc, we,
                Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
                10.0, true, None, false, &clock,
            );
            times_borrowed.push(t1.elapsed().as_nanos() as u64);

            let t0 = Instant::now();
            let mut quote_windows = HashMap::new();
            if let Some(we) = lss_windows.get(&cheap_canon) {
                quote_windows.insert(cheap_canon.clone(), we.clone());
            }
            if let Some(we) = lss_windows.get(&exp_canon) {
                quote_windows.insert(exp_canon.clone(), we.clone());
            }
            let _ = local_prescreen_estimate(
                &signal, &meta_cheap, &meta_expensive, &states, &quote_windows,
                Some(3000.0), None, None, None, Some(10_000_000_000), Some(200_000),
                10.0, true, None, false, &clock,
            );
            times_owned.push(t0.elapsed().as_nanos() as u64);
        }
    }

    times_owned.sort_unstable();
    times_borrowed.sort_unstable();

    let p50_owned = times_owned[BENCH_ITERS * 50 / 100];
    let p90_owned = times_owned[BENCH_ITERS * 90 / 100];
    let p99_owned = times_owned[BENCH_ITERS * 99 / 100];
    let mean_owned: u64 = times_owned.iter().sum::<u64>() / (BENCH_ITERS as u64);

    let p50_borrowed = times_borrowed[BENCH_ITERS * 50 / 100];
    let p90_borrowed = times_borrowed[BENCH_ITERS * 90 / 100];
    let p99_borrowed = times_borrowed[BENCH_ITERS * 99 / 100];
    let mean_borrowed: u64 = times_borrowed.iter().sum::<u64>() / (BENCH_ITERS as u64);

    println!("============================================================");
    println!("MICROBENCHMARK RESULT (n={}, ABBA interleaved):", BENCH_ITERS);
    println!("Baseline Owned:    P50={} ns, P90={} ns, P99={} ns, Mean={} ns", p50_owned, p90_owned, p99_owned, mean_owned);
    println!("Borrowed ZeroCopy: P50={} ns, P90={} ns, P99={} ns, Mean={} ns", p50_borrowed, p90_borrowed, p99_borrowed, mean_borrowed);
    println!("Diff (Borrowed - Baseline): P50={} ns ({:.2}%), Mean={} ns ({:.2}%)",
        (p50_borrowed as i64) - (p50_owned as i64),
        ((p50_borrowed as f64) - (p50_owned as f64)) / (p50_owned as f64) * 100.0,
        (mean_borrowed as i64) - (mean_owned as i64),
        ((mean_borrowed as f64) - (mean_owned as f64)) / (mean_owned as f64) * 100.0
    );
    println!("============================================================");
}
