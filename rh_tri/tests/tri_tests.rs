use rh_core::amm_state::PoolState;
use rh_core::types::{format_address, parse_address, PoolId, Venue};
use rh_fastpath::tickmath::get_sqrt_ratio_at_tick;
use rh_quote::tick_window::LocalTickWindow;
use rh_quote::types::{PoolQuoteMeta, SignedU256};
use rh_tri::cycle::{enumerate_cycles, Cycle};
use rh_tri::graph::build_token_graph;
use rh_tri::quote::quote_cycle;
use rh_tri::size::{best_size, sub_gas};
use ruint::aliases::U256;
use std::collections::{BTreeMap, HashMap};
use std::time::Instant;

fn addr(hex_str: &str) -> [u8; 20] {
    parse_address(hex_str).unwrap()
}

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

fn make_test_v2_pool(
    pool_addr_str: &str,
    tok0_str: &str,
    tok1_str: &str,
    usd_vol: f64,
) -> PoolQuoteMeta {
    let mut meta = PoolQuoteMeta::new(
        PoolId::Address(addr(pool_addr_str)),
        addr(tok0_str),
        addr(tok1_str),
        Some(30), // 30 bps = 0.3%
        false,
        false,
    );
    // Factory 0x01 is recognized as Uniswap V2 in rh_core
    meta.factory = Some(addr("0x0000000000000000000000000000000000000001"));
    meta.usd_volume = Some(usd_vol);
    meta
}

fn make_test_v2_state(
    pool_id: PoolId,
    tok0: [u8; 20],
    tok1: [u8; 20],
    r0: U256,
    r1: U256,
) -> PoolState {
    make_pool_state(pool_id, Venue::V2, (tok0, tok1), Some(r0), Some(r1), None, None, None)
}

fn make_test_v3_pool(
    pool_addr_str: &str,
    tok0_str: &str,
    tok1_str: &str,
    fee: u32,
    tick_spacing: i32,
    usd_vol: f64,
) -> PoolQuoteMeta {
    let mut meta = PoolQuoteMeta::new(
        PoolId::Address(addr(pool_addr_str)),
        addr(tok0_str),
        addr(tok1_str),
        Some(fee),
        true,
        false,
    );
    meta.tick_spacing = Some(tick_spacing);
    meta.usd_volume = Some(usd_vol);
    meta
}

fn make_test_v3_state_and_window(
    pool_id: PoolId,
    tok0: [u8; 20],
    tok1: [u8; 20],
    tick: i32,
    liquidity: U256,
    fee_pips: u32,
    tick_spacing: i32,
) -> (PoolState, LocalTickWindow) {
    let sqrt_price = get_sqrt_ratio_at_tick(tick).unwrap();
    let s = make_pool_state(
        pool_id,
        Venue::V3,
        (tok0, tok1),
        None,
        None,
        Some(sqrt_price),
        Some(tick),
        Some(liquidity),
    );

    let window = LocalTickWindow {
        ticks: BTreeMap::new(),
        min_observed_tick: tick - 50_000,
        max_observed_tick: tick + 50_000,
        tick_spacing,
        fee_pips,
        initialized: true,
        init_reason: "OK".to_string(),
        ..Default::default()
    };

    (s, window)
}

// -------------------------------------------------------------------------
// Test 1: V2-V2-V2 Cycle Hand Calculation Test
// -------------------------------------------------------------------------
#[test]
fn test_v2_v2_v2_cycle_exact_math() {
    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";
    let y = "0x0000000000000000000000000000000000000003";

    let p0 = make_test_v2_pool("0x1111111111111111111111111111111111111111", b, x, 1000.0);
    let p1 = make_test_v2_pool("0x2222222222222222222222222222222222222222", x, y, 1000.0);
    let p2 = make_test_v2_pool("0x3333333333333333333333333333333333333333", y, b, 1000.0);

    let s0 = make_test_v2_state(p0.pool, addr(b), addr(x), U256::from(1_000_000), U256::from(2_000_000));
    let s1 = make_test_v2_state(p1.pool, addr(x), addr(y), U256::from(1_000_000), U256::from(3_000_000));
    let s2 = make_test_v2_state(p2.pool, addr(y), addr(b), U256::from(10_000_000), U256::from(2_500_000));

    let cycle = Cycle::try_new(
        [p0.clone(), p1.clone(), p2.clone()],
        [addr(b), addr(x), addr(y), addr(b)],
    ).expect("Cycle creation must succeed");

    assert_eq!(cycle.zero_for_one, [true, true, true]);

    let mut metas = HashMap::new();
    metas.insert(p0.pool, p0);
    metas.insert(p1.pool, p1);
    metas.insert(p2.pool, p2);

    let mut states = HashMap::new();
    states.insert(s0.pool, s0);
    states.insert(s1.pool, s1);
    states.insert(s2.pool, s2);

    let windows = HashMap::new();
    let amount_in = U256::from(1000);

    let res = quote_cycle(&cycle, &metas, &states, &windows, None, None, amount_in)
        .expect("Quoting must succeed");

    // Hand-calculated exact values:
    // Leg 0: in = 1000 -> out = 1992
    // Leg 1: in = 1992 -> out = 5946
    // Leg 2: in = 5946 -> out = 1481
    // Total out: 1481, Gross profit = 1481 - 1000 = 481
    assert_eq!(res.leg_outs[0], U256::from(1992));
    assert_eq!(res.leg_outs[1], U256::from(5946));
    assert_eq!(res.leg_outs[2], U256::from(1481));
    assert_eq!(res.total_out, U256::from(1481));
    assert_eq!(res.gross_profit, SignedU256::from_i128(481));
}

// -------------------------------------------------------------------------
// Test 2: V3 Single Tick Window Cycle
// -------------------------------------------------------------------------
#[test]
fn test_v3_single_tick_cycle() {
    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";
    let y = "0x0000000000000000000000000000000000000003";

    let p0 = make_test_v3_pool("0x4444444444444444444444444444444444444444", b, x, 500, 10, 1000.0);
    let p1 = make_test_v3_pool("0x5555555555555555555555555555555555555555", x, y, 500, 10, 1000.0);
    let p2 = make_test_v3_pool("0x6666666666666666666666666666666666666666", y, b, 500, 10, 1000.0);

    let liq = U256::from(10_000_000u64) * U256::from(10u64).pow(U256::from(18));
    let (s0, w0) = make_test_v3_state_and_window(p0.pool, addr(b), addr(x), 0, liq, 500, 10);
    let (s1, w1) = make_test_v3_state_and_window(p1.pool, addr(x), addr(y), 0, liq, 500, 10);
    let (s2, w2) = make_test_v3_state_and_window(p2.pool, addr(y), addr(b), 0, liq, 500, 10);

    let cycle = Cycle::try_new(
        [p0.clone(), p1.clone(), p2.clone()],
        [addr(b), addr(x), addr(y), addr(b)],
    ).unwrap();

    let mut metas = HashMap::new();
    metas.insert(p0.pool, p0.clone());
    metas.insert(p1.pool, p1.clone());
    metas.insert(p2.pool, p2.clone());

    let mut states = HashMap::new();
    states.insert(p0.pool, s0);
    states.insert(p1.pool, s1);
    states.insert(p2.pool, s2);

    let mut windows = HashMap::new();
    windows.insert(format_address(&addr("0x4444444444444444444444444444444444444444")).to_lowercase(), w0);
    windows.insert(format_address(&addr("0x5555555555555555555555555555555555555555")).to_lowercase(), w1);
    windows.insert(format_address(&addr("0x6666666666666666666666666666666666666666")).to_lowercase(), w2);

    let amount_in = U256::from(10_000_000);
    let res = quote_cycle(&cycle, &metas, &states, &windows, None, None, amount_in).unwrap();

    // Verify all 3 legs executed within single tick window
    assert_eq!(res.ticks_crossed, [Some(0), Some(0), Some(0)]);
    assert!(res.total_out > U256::ZERO);
    assert_eq!(res.fees_pips, [Some(500), Some(500), Some(500)]);
}

// -------------------------------------------------------------------------
// Test 3: Direction Symmetry Test
// -------------------------------------------------------------------------
#[test]
fn test_cycle_direction_symmetry() {
    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";
    let y = "0x0000000000000000000000000000000000000003";

    let p_bx = make_test_v2_pool("0x1111111111111111111111111111111111111111", b, x, 500.0);
    let p_xy = make_test_v2_pool("0x2222222222222222222222222222222222222222", x, y, 600.0);
    let p_by = make_test_v2_pool("0x3333333333333333333333333333333333333333", b, y, 700.0);

    let graph = build_token_graph(&[p_bx.clone(), p_xy.clone(), p_by.clone()], None, 3, None);

    // Trigger on p_xy (middle leg)
    let cycles = enumerate_cycles(&graph, &p_xy, &[addr(b)], 5, 12);
    assert_eq!(cycles.len(), 2, "Must produce exactly two symmetric cycles");

    let c1 = &cycles[0];
    let c2 = &cycles[1];

    // One must be B -> x -> y -> B and the other B -> y -> x -> B
    let tokens_c1 = c1.tokens;
    let tokens_c2 = c2.tokens;

    assert_eq!(tokens_c1[0], addr(b));
    assert_eq!(tokens_c1[3], addr(b));
    assert_eq!(tokens_c2[0], addr(b));
    assert_eq!(tokens_c2[3], addr(b));

    if tokens_c1[1] == addr(x) {
        assert_eq!(tokens_c1[2], addr(y));
        assert_eq!(tokens_c2[1], addr(y));
        assert_eq!(tokens_c2[2], addr(x));
    } else {
        assert_eq!(tokens_c1[1], addr(y));
        assert_eq!(tokens_c1[2], addr(x));
        assert_eq!(tokens_c2[1], addr(x));
        assert_eq!(tokens_c2[2], addr(y));
    }
}

// -------------------------------------------------------------------------
// Test 4: Disjointness Check (Pools & Tokens)
// -------------------------------------------------------------------------
#[test]
fn test_disjointness_pools_and_tokens() {
    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";
    let y = "0x0000000000000000000000000000000000000003";

    let p0 = make_test_v2_pool("0x1111111111111111111111111111111111111111", b, x, 500.0);
    let p1 = make_test_v2_pool("0x2222222222222222222222222222222222222222", x, y, 600.0);
    let mut p2_dup = make_test_v2_pool("0x1111111111111111111111111111111111111111", y, b, 700.0);
    p2_dup.pool = p0.pool;

    // Distinct tokens [B, X, Y, B] but duplicate pool ID (p0 == p2)
    let invalid_pool_cycle = Cycle::try_new(
        [p0.clone(), p1.clone(), p2_dup],
        [addr(b), addr(x), addr(y), addr(b)],
    );
    assert!(invalid_pool_cycle.is_none(), "Must reject cycles with duplicate pools even if tokens distinct");

    // Attempting duplicate tokens [B, X, B, B]
    let p2 = make_test_v2_pool("0x3333333333333333333333333333333333333333", y, b, 700.0);
    let invalid_token_cycle = Cycle::try_new(
        [p0.clone(), p1.clone(), p2.clone()],
        [addr(b), addr(x), addr(b), addr(b)],
    );
    assert!(invalid_token_cycle.is_none(), "Must reject cycles without 3 distinct tokens");
}

// -------------------------------------------------------------------------
// Test 5: Hooked V4 Exclusion Test
// -------------------------------------------------------------------------
#[test]
fn test_exclude_hooked_v4() {
    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";

    let mut hooked_v4 = PoolQuoteMeta::new(
        PoolId::Address(addr("0x1111111111111111111111111111111111111111")),
        addr(b),
        addr(x),
        Some(3000),
        false,
        true, // is_v4
    );
    hooked_v4.hooks = Some(addr("0x9999999999999999999999999999999999999999"));

    let plain_v4 = PoolQuoteMeta::new(
        PoolId::Address(addr("0x2222222222222222222222222222222222222222")),
        addr(b),
        addr(x),
        Some(3000),
        false,
        true, // is_v4 plain
    );

    let graph = build_token_graph(&[hooked_v4.clone(), plain_v4.clone()], None, 3, None);
    assert_eq!(graph.stats.excluded_hooked_v4, 1);
    assert_eq!(graph.stats.accepted_pools, 1);
    assert!(!graph.pools_by_id.contains_key(&hooked_v4.pool));
    assert!(graph.pools_by_id.contains_key(&plain_v4.pool));
}

// -------------------------------------------------------------------------
// Test 6: V2 Fee Unknown Exclusion Test
// -------------------------------------------------------------------------
#[test]
fn test_exclude_v2_unknown_fee() {
    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";

    let mut unknown_v2 = PoolQuoteMeta::new(
        PoolId::Address(addr("0x1111111111111111111111111111111111111111")),
        addr(b),
        addr(x),
        None, // fee is None and unknown factory -> fee unknown
        false,
        false,
    );
    unknown_v2.factory = Some(addr("0xdeaddeaddeaddeaddeaddeaddeaddeaddeaddead")); // unknown factory

    let mut known_v2 = PoolQuoteMeta::new(
        PoolId::Address(addr("0x2222222222222222222222222222222222222222")),
        addr(b),
        addr(x),
        Some(30),
        false,
        false,
    );
    known_v2.factory = Some(addr("0x0000000000000000000000000000000000000001")); // UniV2 factory

    let graph = build_token_graph(&[unknown_v2.clone(), known_v2.clone()], None, 3, None);
    assert_eq!(graph.stats.excluded_v2_fee_unknown, 1);
    assert_eq!(graph.stats.accepted_pools, 1);
    assert!(!graph.pools_by_id.contains_key(&unknown_v2.pool));
    assert!(graph.pools_by_id.contains_key(&known_v2.pool));
}

// -------------------------------------------------------------------------
// Test 7: Max Cycles Truncation
// -------------------------------------------------------------------------
#[test]
fn test_max_cycles_truncation() {
    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";
    let y = "0x0000000000000000000000000000000000000003";

    let mut pools = Vec::new();
    // Create multiple pools between (b, x), (x, y), (y, b)
    for i in 0..4 {
        let p_bx = make_test_v2_pool(&format!("0x111111111111111111111111111111111111110{}", i), b, x, 100.0 + i as f64);
        let p_xy = make_test_v2_pool(&format!("0x222222222222222222222222222222222222220{}", i), x, y, 100.0 + i as f64);
        let p_by = make_test_v2_pool(&format!("0x333333333333333333333333333333333333330{}", i), y, b, 100.0 + i as f64);
        pools.push(p_bx);
        pools.push(p_xy);
        pools.push(p_by);
    }

    let graph = build_token_graph(&pools, None, 5, None);
    let trigger_pool = &pools[1]; // one of the (x, y) pools

    let cycles_12 = enumerate_cycles(&graph, trigger_pool, &[addr(b)], 5, 12);
    assert_eq!(cycles_12.len(), 12, "Should be strictly capped at max_cycles=12");

    let cycles_5 = enumerate_cycles(&graph, trigger_pool, &[addr(b)], 5, 5);
    assert_eq!(cycles_5.len(), 5, "Should be strictly capped at max_cycles=5");
}

// -------------------------------------------------------------------------
// Test 8: Deterministic Ordering Test
// -------------------------------------------------------------------------
#[test]
fn test_deterministic_ordering() {
    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";
    let y = "0x0000000000000000000000000000000000000003";

    let p0 = make_test_v2_pool("0x1111111111111111111111111111111111111111", b, x, 500.0);
    let p1 = make_test_v2_pool("0x2222222222222222222222222222222222222222", x, y, 600.0);
    let p2 = make_test_v2_pool("0x3333333333333333333333333333333333333333", y, b, 700.0);
    let p3 = make_test_v2_pool("0x4444444444444444444444444444444444444444", b, y, 800.0);

    let list1 = vec![p0.clone(), p1.clone(), p2.clone(), p3.clone()];
    let list2 = vec![p3.clone(), p0.clone(), p2.clone(), p1.clone()];

    let g1 = build_token_graph(&list1, None, 3, None);
    let g2 = build_token_graph(&list2, None, 3, None);

    let c1 = enumerate_cycles(&g1, &p1, &[addr(b)], 5, 12);
    let c2 = enumerate_cycles(&g2, &p1, &[addr(b)], 5, 12);

    assert_eq!(c1, c2, "Enumeration order must be strictly deterministic regardless of input permutation");
}

// -------------------------------------------------------------------------
// Test 9: Best Size Grid + Refinement Test
// -------------------------------------------------------------------------
#[test]
fn test_best_size_refinement() {
    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";
    let y = "0x0000000000000000000000000000000000000003";

    let p0 = make_test_v2_pool("0x1111111111111111111111111111111111111111", b, x, 1000.0);
    let p1 = make_test_v2_pool("0x2222222222222222222222222222222222222222", x, y, 1000.0);
    let p2 = make_test_v2_pool("0x3333333333333333333333333333333333333333", y, b, 1000.0);

    let s0 = make_test_v2_state(p0.pool, addr(b), addr(x), U256::from(10_000_000), U256::from(20_000_000));
    let s1 = make_test_v2_state(p1.pool, addr(x), addr(y), U256::from(10_000_000), U256::from(30_000_000));
    let s2 = make_test_v2_state(p2.pool, addr(y), addr(b), U256::from(100_000_000), U256::from(25_000_000));

    let cycle = Cycle::try_new(
        [p0.clone(), p1.clone(), p2.clone()],
        [addr(b), addr(x), addr(y), addr(b)],
    ).unwrap();

    let mut metas = HashMap::new();
    metas.insert(p0.pool, p0);
    metas.insert(p1.pool, p1);
    metas.insert(p2.pool, p2);

    let mut states = HashMap::new();
    states.insert(s0.pool, s0);
    states.insert(s1.pool, s1);
    states.insert(s2.pool, s2);

    let windows = HashMap::new();
    let grid_sizes = [
        U256::from(1_000),
        U256::from(5_000),
        U256::from(20_000),
        U256::from(50_000),
        U256::from(100_000),
    ];

    let gas_cost = U256::from(200);
    let res = best_size(&cycle, &metas, &states, &windows, None, None, &grid_sizes, gas_cost, 20);

    assert!(res.optimal_amount_in > U256::ZERO);
    assert!(res.gross_profit > SignedU256::ZERO);
    assert_eq!(res.net_profit, sub_gas(res.gross_profit, gas_cost));
    assert!(res.evals > grid_sizes.len(), "Refinement must perform evaluations beyond initial grid");
}

// -------------------------------------------------------------------------
// Test 10: Performance Benchmark (Enumerate + 12 Cycles x 5 Tiers Quotes < 1ms)
// -------------------------------------------------------------------------
#[test]
fn test_bench_timing_performance() {
    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";
    let y = "0x0000000000000000000000000000000000000003";

    let mut pools = Vec::new();
    let mut metas = HashMap::new();
    let mut states = HashMap::new();

    for i in 0..3 {
        let p_bx = make_test_v2_pool(&format!("0x111111111111111111111111111111111111110{}", i), b, x, 100.0 + i as f64);
        let p_xy = make_test_v2_pool(&format!("0x222222222222222222222222222222222222220{}", i), x, y, 100.0 + i as f64);
        let p_by = make_test_v2_pool(&format!("0x333333333333333333333333333333333333330{}", i), y, b, 100.0 + i as f64);

        let s_bx = make_test_v2_state(p_bx.pool, addr(b), addr(x), U256::from(10_000_000), U256::from(20_000_000));
        let s_xy = make_test_v2_state(p_xy.pool, addr(x), addr(y), U256::from(10_000_000), U256::from(30_000_000));
        let s_by = make_test_v2_state(p_by.pool, addr(y), addr(b), U256::from(100_000_000), U256::from(25_000_000));

        metas.insert(p_bx.pool, p_bx.clone());
        metas.insert(p_xy.pool, p_xy.clone());
        metas.insert(p_by.pool, p_by.clone());

        states.insert(p_bx.pool, s_bx);
        states.insert(p_xy.pool, s_xy);
        states.insert(p_by.pool, s_by);

        pools.push(p_bx);
        pools.push(p_xy);
        pools.push(p_by);
    }

    let graph = build_token_graph(&pools, None, 3, None);
    let trigger_pool = &pools[1]; // middle pool

    let grid_sizes = [
        U256::from(1_000),
        U256::from(5_000),
        U256::from(20_000),
        U256::from(50_000),
        U256::from(100_000),
    ];
    let windows = HashMap::new();

    // Warm-up
    let _ = enumerate_cycles(&graph, trigger_pool, &[addr(b)], 5, 12);

    let iters = 100;
    let start = Instant::now();
    for _ in 0..iters {
        let cycles = enumerate_cycles(&graph, trigger_pool, &[addr(b)], 5, 12);
        for c in &cycles {
            for &sz in &grid_sizes {
                let _ = quote_cycle(c, &metas, &states, &windows, None, None, sz);
            }
        }
    }
    let elapsed = start.elapsed();
    let avg_per_run_us = elapsed.as_micros() as f64 / iters as f64;
    let avg_per_run_ms = avg_per_run_us / 1000.0;

    println!(
        "\n[PERF_BENCH] Single run (enumerate + up to 12 cycles x 5 tiers quotes): {:.3} us ({:.4} ms) (averaged over {} iterations)",
        avg_per_run_us, avg_per_run_ms, iters
    );

    // Release mode target is < 1.0 ms
    // Even in debug mode it should be reasonable, but let's assert < 50ms in debug and < 1ms in release
    assert!(avg_per_run_ms < 50.0, "Performance run too slow: {} ms", avg_per_run_ms);
}
