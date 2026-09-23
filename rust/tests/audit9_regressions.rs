use rh_ats::error::AtsError;
use rh_ats::models::{
    Amount, TokenId, UniswapV3Pool, compute_q0_dislocation_bps, get_sqrt_ratio_at_tick,
};
use ruint::aliases::U256;

#[test]
fn test_sqrt_vs_price_dislocation() {
    // Audit 9 Probe 3: naive sqrt dislocation was |s1 - s2| * 10000 / s1 = 1.0 bps
    // The exact squared price dislocation is |s1^2 - s2^2| / s1^2 * 10000 = 19999 / 100000000 * 10000 = 1.9999 bps.
    let s1 = U256::from(10000);
    let s2 = U256::from(9999);
    let dislocation_bps = compute_q0_dislocation_bps(s1, s2);

    assert!(
        (dislocation_bps - 1.9999).abs() < 1e-4,
        "Expected 1.9999 bps, got {}",
        dislocation_bps
    );
    assert_ne!(
        dislocation_bps, 1.0,
        "Must not compute naive sqrt difference (1.0 bps)"
    );

    // Identical prices have zero dislocation
    assert_eq!(compute_q0_dislocation_bps(s1, s1), 0.0);
}

#[test]
fn test_uninitialized_pool_no_quote() {
    let weth = TokenId::new(4663, "0x0bd7d308f8e1639fab988df18a8011f41eacad73").unwrap();
    let usdg = TokenId::new(4663, "0x5fc5360d0400a0fd4f2af552add042d716f1d168").unwrap();

    // Pool initialized with 0 liquidity (uninitialized on-chain state)
    let pool = UniswapV3Pool::new(
        "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        weth.clone(),
        usdg.clone(),
        100,
        1,
        U256::ZERO,
        0,
        0,
        -887272,
        887272,
    )
    .unwrap();

    let amt = Amount::parse("100000000").unwrap(); // 100 USDG
    let quote_res = pool.quote(&usdg, &amt);

    // Uninitialized pool with zero liquidity cannot produce positive swap output
    match quote_res {
        Ok(out) => assert_eq!(out.0, U256::ZERO),
        Err(AtsError::Unsupported("STATE_RANGE_INCOMPLETE")) => (),
        Err(e) => panic!("Expected STATE_RANGE_INCOMPLETE, got {:?}", e),
    }

    // Verify uninitialized pool 2 (e.g. tick_spacing 10, fee 500) behaves identically
    let pool2 = UniswapV3Pool::new(
        "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
        weth.clone(),
        usdg.clone(),
        500,
        10,
        U256::ZERO,
        0,
        0,
        -887272,
        887272,
    )
    .unwrap();

    let quote2_res = pool2.quote(&weth, &amt);
    match quote2_res {
        Ok(out) => assert_eq!(out.0, U256::ZERO),
        Err(AtsError::Unsupported("STATE_RANGE_INCOMPLETE")) => (),
        Err(e) => panic!("Expected STATE_RANGE_INCOMPLETE, got {:?}", e),
    }

    // Two-leg cycle routing USDG -> pool1 -> WETH -> pool2 -> USDG
    // When either pool is uninitialized, the full cycle quote cannot succeed with positive output.
    let cycle_res = pool.quote(&usdg, &amt).and_then(|weth_out| {
        if weth_out.0 == U256::ZERO {
            Ok(Amount(U256::ZERO))
        } else {
            pool2.quote(&weth, &weth_out)
        }
    });
    match cycle_res {
        Ok(out) => assert_eq!(out.0, U256::ZERO),
        Err(AtsError::Unsupported("STATE_RANGE_INCOMPLETE")) => (),
        Err(e) => panic!("Expected STATE_RANGE_INCOMPLETE, got {:?}", e),
    }
}

#[test]
fn test_active_tick_range_refuses_unknown_cross() {
    let weth = TokenId::new(4663, "0x0bd7d308f8e1639fab988df18a8011f41eacad73").unwrap();
    let usdg = TokenId::new(4663, "0x5fc5360d0400a0fd4f2af552add042d716f1d168").unwrap();

    let mut pool = UniswapV3Pool::new(
        "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        weth.clone(),
        usdg.clone(),
        100,
        1,
        U256::from(1) << 96,
        0,
        0,
        -887272,
        887272,
    )
    .unwrap();

    // Update pool state with active tick = 100, liquidity = 1,000,000,000
    // tick_spacing = 1, so active range is [100, 101]
    let sqrt_price_100 = get_sqrt_ratio_at_tick(100).unwrap();
    pool.update_state_active_tick(sqrt_price_100, 1_000_000_000, 100);

    assert_eq!(pool.min_tick, 100);
    assert_eq!(pool.max_tick, 101);

    // A large swap that pushes outside [100, 101] MUST be refused with STATE_RANGE_INCOMPLETE
    let large_amt = Amount::parse("1000000000000000000").unwrap(); // huge amount
    let res = pool.quote(&usdg, &large_amt);

    match res {
        Err(AtsError::Unsupported("STATE_RANGE_INCOMPLETE")) => (),
        other => panic!(
            "Expected STATE_RANGE_INCOMPLETE when crossing unverified ticks, got {:?}",
            other
        ),
    }
}

#[test]
fn test_bidirectional_quotes_distinct() {
    let weth = TokenId::new(4663, "0x0bd7d308f8e1639fab988df18a8011f41eacad73").unwrap();
    let usdg = TokenId::new(4663, "0x5fc5360d0400a0fd4f2af552add042d716f1d168").unwrap();

    // Pool 1: fee 100 (0.01%), tick_spacing 1
    let mut pool1 = UniswapV3Pool::new(
        "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        weth.clone(),
        usdg.clone(),
        100,
        1,
        U256::ZERO,
        0,
        0,
        -887272,
        887272,
    )
    .unwrap();

    // Pool 2: fee 500 (0.05%), tick_spacing 10
    let mut pool2 = UniswapV3Pool::new(
        "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
        weth.clone(),
        usdg.clone(),
        500,
        10,
        U256::ZERO,
        0,
        0,
        -887272,
        887272,
    )
    .unwrap();

    // Set dislocated pool states: tick 0 on pool1, tick 10 on pool2
    let sqrt_0 = get_sqrt_ratio_at_tick(0).unwrap();
    let sqrt_10 = get_sqrt_ratio_at_tick(10).unwrap();
    pool1.update_state_active_tick(sqrt_0, 100_000_000_000_000_000, 0);
    pool1.min_tick = -100;
    pool1.max_tick = 100;

    pool2.update_state_active_tick(sqrt_10, 100_000_000_000_000_000, 10);
    pool2.min_tick = -100;
    pool2.max_tick = 100;

    let amt_in = Amount::parse("100000000").unwrap(); // 100 USDG

    // Direction A: USDG -> Pool 1 (0.01%) -> WETH -> Pool 2 (0.05%) -> USDG
    let weth_out_a = pool1.quote(&usdg, &amt_in).unwrap();
    let usdg_out_a = pool2.quote(&weth, &weth_out_a).unwrap();

    // Direction B: USDG -> Pool 2 (0.05%) -> WETH -> Pool 1 (0.01%) -> USDG
    let weth_out_b = pool2.quote(&usdg, &amt_in).unwrap();
    let usdg_out_b = pool1.quote(&weth, &weth_out_b).unwrap();

    let gross_a = (usdg_out_a.0.to::<u128>() as i128) - (amt_in.0.to::<u128>() as i128);
    let gross_b = (usdg_out_b.0.to::<u128>() as i128) - (amt_in.0.to::<u128>() as i128);

    // Because pools have asymmetric fees (100 vs 500) and dislocated price points,
    // intermediate and output amounts are distinctly evaluated.
    assert!(usdg_out_a.0 > U256::ZERO);
    assert!(usdg_out_b.0 > U256::ZERO);
    assert_ne!(
        weth_out_a.0, weth_out_b.0,
        "Intermediate amounts must be distinct across asymmetric routes"
    );
    assert_ne!(
        usdg_out_a.0, usdg_out_b.0,
        "Output amounts must be distinct across asymmetric routes"
    );
    assert_ne!(gross_a, gross_b, "Gross edges must be distinct");
}
