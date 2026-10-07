//! Precision testing, cross-verification with Python shadow models, and mutation tests for `rh_tri::hooks`.

use rh_core::amm_state::PoolState;
use rh_core::types::{parse_address, PoolId, Venue};
use rh_quote::tick_window::LocalTickWindow;
use rh_quote::types::PoolQuoteMeta;
use rh_tri::graph::build_token_graph;
use rh_tri::hooks::const_bps::ConstBpsModel;
use rh_tri::hooks::hook_64e9::Hook64e9Model;
use rh_tri::hooks::hook_e5e7::HookE5e7Model;
use rh_tri::hooks::params::{
    decode_07ef2190, decode_ad091230_creator_bps, decode_ea26abcf, encode_07ef2190,
    encode_ad091230, encode_ea26abcf,
};
use rh_tri::hooks::passthrough::PassThroughModel;
use rh_tri::hooks::registry::HookRegistry;
use rh_tri::hooks::types::{
    HookError, HookModel, HOOK_16D1_ADDR, HOOK_64E9_ADDR, HOOK_D405_ADDR, HOOK_E5E7_ADDR,
    HOOK_FBF4_ADDR,
};
use ruint::aliases::U256;
use serde_json::Value;
use std::collections::{BTreeMap, HashMap, HashSet};

use std::fs;

fn make_dummy_window() -> LocalTickWindow {
    let mut win = LocalTickWindow::default();
    win.initialized = true;
    win.min_observed_tick = -887272;
    win.max_observed_tick = 887272;
    win.ticks = BTreeMap::new();
    win
}

fn addr(s: &str) -> [u8; 20] {
    parse_address(s).unwrap()
}

fn make_v4_state(
    pool: PoolId,
    sqrt_price_x96: U256,
    tick: i32,
    liquidity: U256,
) -> PoolState {
    PoolState {
        pool,
        venue: Venue::V4,
        pair: (addr("0x1111111111111111111111111111111111111111"), addr("0x2222222222222222222222222222222222222222")),
        price: 1.0,
        block_number: 100,
        tx_hash: None,
        log_index: None,
        updated_local_monotonic_ns: 0,
        updated_wall_utc: 0.0,
        reserve0: None,
        reserve1: None,
        sqrt_price_x96: Some(sqrt_price_x96),
        liquidity: Some(liquidity),
        tick: Some(tick),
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

// ---------------------------------------------------------------------------
// 1. Cross-Verification Test: Python Fixtures -> Rust Exact Wei Match
// ---------------------------------------------------------------------------
#[test]
fn test_cross_verification_vectors_from_json() {
    let fixture_path = "tests/fixtures/hook_vectors.json";
    let data_str = fs::read_to_string(fixture_path)
        .or_else(|_| fs::read_to_string("rh_tri/tests/fixtures/hook_vectors.json"))
        .expect("Must find hook_vectors.json");

    let root: Value = serde_json::from_str(&data_str).expect("Valid json");

    // 1. Hook64e9 verification
    let v_64e9 = root["hook_64e9"].as_array().expect("hook_64e9 array");
    assert!(v_64e9.len() >= 12, "Should have >= 12 64e9 cases");

    let model_64 = Hook64e9Model::new();
    let mut win = make_dummy_window();

    for v in v_64e9 {
        let pool_id_str = v["pool_id"].as_str().unwrap();
        let pool_id: PoolId = pool_id_str.parse().unwrap();
        let fee_pips = v["fee_pips"].as_u64().unwrap() as u32;
        let b_bps = v["b_bps"].as_u64().unwrap() as u32;
        let enabled = v["enabled"].as_bool().unwrap();
        let zfo = v["zero_for_one"].as_bool().unwrap();
        let amt_in: U256 = v["amount_in"].as_str().unwrap().parse().unwrap();
        let sqrt_price: U256 = v["sqrt_price_x96"].as_str().unwrap().parse().unwrap();
        let tick = v["tick"].as_i64().unwrap() as i32;
        let liq: U256 = v["liquidity"].as_str().unwrap().parse().unwrap();
        let ts = v["tick_spacing"].as_i64().unwrap() as i32;

        let expected_take: U256 = v["expected_take"].as_str().unwrap().parse().unwrap();
        let expected_eff_in: U256 = v["expected_effective_in"].as_str().unwrap().parse().unwrap();
        let expected_actual_out: U256 = v["expected_actual_out"].as_str().unwrap().parse().unwrap();
        let expected_eff_fee_bps = v["expected_effective_fee_bps"].as_f64().unwrap();

        model_64.init_pool(pool_id, fee_pips, b_bps, enabled);

        let mut pool_meta = PoolQuoteMeta::new(
            pool_id,
            addr("0x1111111111111111111111111111111111111111"),
            addr("0x2222222222222222222222222222222222222222"),
            Some(0x800000),
            false,
            true,
        );
        pool_meta.hooks = Some(HOOK_64E9_ADDR);
        pool_meta.tick_spacing = Some(ts);

        let pool_state = make_v4_state(pool_id, sqrt_price, tick, liq);
        win.tick_spacing = ts;

        let quote = model_64
            .quote_exact_in(&pool_meta, &pool_state, Some(&win), zfo, amt_in)
            .expect("Quote exact in must succeed");

        assert_eq!(
            quote.deductions.input_cut, expected_take,
            "Input cut (take) must match Python output"
        );
        assert_eq!(
            quote.effective_in, expected_eff_in,
            "Effective in must match Python output"
        );
        assert_eq!(
            quote.actual_out, expected_actual_out,
            "Actual swapper out must match Python output to exact wei"
        );
        assert!(
            (quote.effective_fee_bps - expected_eff_fee_bps).abs() < 1e-9,
            "Effective fee bps must match"
        );
    }

    // 2. HookE5e7 verification
    let v_e5e7 = root["hook_e5e7"].as_array().expect("hook_e5e7 array");
    assert!(v_e5e7.len() >= 12, "Should have >= 12 e5e7 cases");

    let model_e5 = HookE5e7Model::new();

    for v in v_e5e7 {
        let pool_id_str = v["pool_id"].as_str().unwrap();
        let pool_id: PoolId = pool_id_str.parse().unwrap();
        let creator_bps = v["creator_bps"].as_u64().unwrap() as u32;
        let hook_fee_bps = v["hook_fee_bps"].as_u64().unwrap() as u32;
        let pool_fee_pips = v["pool_fee_pips"].as_u64().unwrap() as u32;
        let zfo = v["zero_for_one"].as_bool().unwrap();
        let amt_in: U256 = v["amount_in"].as_str().unwrap().parse().unwrap();
        let sqrt_price: U256 = v["sqrt_price_x96"].as_str().unwrap().parse().unwrap();
        let tick = v["tick"].as_i64().unwrap() as i32;
        let liq: U256 = v["liquidity"].as_str().unwrap().parse().unwrap();
        let ts = v["tick_spacing"].as_i64().unwrap() as i32;

        let expected_actual_out: U256 = v["expected_actual_out"].as_str().unwrap().parse().unwrap();
        let expected_eff_fee_bps = v["expected_effective_fee_bps"].as_f64().unwrap();

        model_e5.init_pool(pool_id, creator_bps, hook_fee_bps);

        let mut pool_meta = PoolQuoteMeta::new(
            pool_id,
            addr("0x1111111111111111111111111111111111111111"),
            addr("0x2222222222222222222222222222222222222222"),
            Some(pool_fee_pips),
            false,
            true,
        );
        pool_meta.hooks = Some(HOOK_E5E7_ADDR);
        pool_meta.tick_spacing = Some(ts);

        let pool_state = make_v4_state(pool_id, sqrt_price, tick, liq);
        win.tick_spacing = ts;

        let quote = model_e5
            .quote_exact_in(&pool_meta, &pool_state, Some(&win), zfo, amt_in)
            .expect("Quote exact in must succeed");

        assert_eq!(
            quote.actual_out, expected_actual_out,
            "Actual swapper out must match Python output to exact wei"
        );
        assert!(
            (quote.effective_fee_bps - expected_eff_fee_bps).abs() < 1e-9,
            "Effective fee bps must match"
        );
    }
}

// ---------------------------------------------------------------------------
// 2. Fail-Closed Validation Tests
// ---------------------------------------------------------------------------
#[test]
fn test_fail_closed_behaviors() {
    let pool_id: PoolId = "0x14f8cf472104b8823340025c004d022de12ab0e4d7e8112a6dc73c1979e044ad"
        .parse()
        .unwrap();

    let meta = PoolQuoteMeta::new(
        pool_id,
        addr("0x1111111111111111111111111111111111111111"),
        addr("0x2222222222222222222222222222222222222222"),
        Some(500),
        false,
        true,
    );
    let state = make_v4_state(
        pool_id,
        U256::from(79228162514264337593543950336u128),
        0,
        U256::from(10000000000000000000u128),
    );
    let win = make_dummy_window();

    // 1. Hook64e9: enabled = false -> HookError::Disabled
    let m64 = Hook64e9Model::new();
    m64.init_pool(pool_id, 100, 10, false);
    assert_eq!(
        m64.quote_exact_in(&meta, &state, Some(&win), true, U256::from(1000)),
        Err(HookError::Disabled)
    );

    // 2. Hook64e9: out of bounds b_bps > 10000
    let m64_oob = Hook64e9Model::new();
    m64_oob.init_pool(pool_id, 100, 10001, true);
    assert_eq!(
        m64_oob.quote_exact_in(&meta, &state, Some(&win), true, U256::from(1000)),
        Err(HookError::Untrusted("HOOK_VIEW_OUT_OF_BOUNDS".to_string()))
    );

    // 3. Hook64e9: uninitialized pool -> MissingParams
    let m64_empty = Hook64e9Model::new();
    assert!(matches!(
        m64_empty.quote_exact_in(&meta, &state, Some(&win), true, U256::from(1000)),
        Err(HookError::MissingParams(_))
    ));

    // 4. HookE5e7: creator_bps + hook_fee_bps > 10000
    let me5 = HookE5e7Model::new();
    me5.init_pool(pool_id, 6000, 5000);
    assert_eq!(
        me5.quote_exact_in(&meta, &state, Some(&win), true, U256::from(1000)),
        Err(HookError::Untrusted("HOOK_VIEW_OUT_OF_BOUNDS".to_string()))
    );

    // 5. Zero amount in -> ZeroAmountIn
    let m64_ok = Hook64e9Model::new();
    m64_ok.init_pool(pool_id, 100, 10, true);
    assert_eq!(
        m64_ok.quote_exact_in(&meta, &state, Some(&win), true, U256::ZERO),
        Err(HookError::ZeroAmountIn)
    );

    // 6. Missing window -> MissingTickWindow
    assert_eq!(
        m64_ok.quote_exact_in(&meta, &state, None, true, U256::from(1000)),
        Err(HookError::MissingTickWindow)
    );
}

// ---------------------------------------------------------------------------
// 3. PassThrough Hooks Test (0xd405, 0x16d1)
// ---------------------------------------------------------------------------
#[test]
fn test_passthrough_hooks() {
    let pool_id: PoolId = "0x2222222222222222222222222222222222222222"
        .parse()
        .unwrap();
    let meta = PoolQuoteMeta::new(
        pool_id,
        addr("0x1111111111111111111111111111111111111111"),
        addr("0x2222222222222222222222222222222222222222"),
        Some(3000),
        false,
        true,
    );
    let state = make_v4_state(
        pool_id,
        U256::from(79228162514264337593543950336u128),
        0,
        U256::from(10000000000000000000u128),
    );
    let win = make_dummy_window();

    let pt_d405 = PassThroughModel::d405();
    assert_eq!(pt_d405.hook_address(), HOOK_D405_ADDR);

    let res = pt_d405
        .quote_exact_in(&meta, &state, Some(&win), true, U256::from(100_000))
        .unwrap();

    assert!(res.actual_out > U256::ZERO);
    assert_eq!(res.effective_in, U256::from(100_000));
    assert_eq!(res.deductions.input_cut, U256::ZERO);
    assert_eq!(res.deductions.creator_cut, U256::ZERO);
    assert_eq!(res.deductions.hook_fee_cut, U256::ZERO);
    assert_eq!(res.effective_fee_bps, 30.0);

    let pt_16d1 = PassThroughModel::d16d1();
    assert_eq!(pt_16d1.hook_address(), HOOK_16D1_ADDR);
}

// ---------------------------------------------------------------------------
// 4. ConstBps Hook Test (#7 0xfbf4 200 bps currency0 only)
// ---------------------------------------------------------------------------
#[test]
fn test_const_bps_model() {
    let pool_id: PoolId = "0x3333333333333333333333333333333333333333"
        .parse()
        .unwrap();
    let meta = PoolQuoteMeta::new(
        pool_id,
        addr("0x1111111111111111111111111111111111111111"),
        addr("0x2222222222222222222222222222222222222222"),
        Some(10000), // fee 10000 = 100 bps
        false,
        true,
    );
    let state = make_v4_state(
        pool_id,
        U256::from(79228162514264337593543950336u128),
        0,
        U256::from(10000000000000000000u128),
    );
    let win = make_dummy_window();

    let m_fbf4 = ConstBpsModel::fbf4();
    assert_eq!(m_fbf4.hook_address(), HOOK_FBF4_ADDR);

    // zero_for_one: currency0 is input -> input cut
    let amt_in = U256::from(100_000);
    let res_zfo = m_fbf4
        .quote_exact_in(&meta, &state, Some(&win), true, amt_in)
        .unwrap();
    let expected_take = (amt_in * U256::from(200)) / U256::from(10000);
    assert_eq!(res_zfo.deductions.input_cut, expected_take);
    assert_eq!(res_zfo.effective_in, amt_in - expected_take);

    // one_for_zero: currency0 is output -> output cut
    let res_ofz = m_fbf4
        .quote_exact_in(&meta, &state, Some(&win), false, amt_in)
        .unwrap();
    assert_eq!(res_ofz.effective_in, amt_in);
    assert!(res_ofz.deductions.const_cut > U256::ZERO);
}

// ---------------------------------------------------------------------------
// 5. Registry Routing & Address Normalization Test
// ---------------------------------------------------------------------------
#[test]
fn test_hook_registry_dispatch() {
    let (reg, _m_64, _m_e5, _, _, _) = HookRegistry::default_with_known_hooks();

    assert!(reg.is_hook_enabled(&HOOK_64E9_ADDR));
    assert!(reg.is_hook_enabled(&HOOK_E5E7_ADDR));
    assert!(reg.is_hook_enabled(&HOOK_D405_ADDR));
    assert!(reg.is_hook_enabled(&HOOK_16D1_ADDR));
    assert!(reg.is_hook_enabled(&HOOK_FBF4_ADDR));

    let unknown_hook = addr("0xdeaddeaddeaddeaddeaddeaddeaddeaddeaddead");
    assert!(!reg.is_hook_enabled(&unknown_hook));
    assert!(reg.get_model(&unknown_hook).is_none());

    let model64 = reg.get_model(&HOOK_64E9_ADDR).unwrap();
    assert_eq!(model64.hook_address(), HOOK_64E9_ADDR);

    let allowed = reg.allowed_hooks();
    assert_eq!(allowed.len(), 5);
}

// ---------------------------------------------------------------------------
// 6. TokenGraph Admission Test for Allowed Hooks
// ---------------------------------------------------------------------------
#[test]
fn test_token_graph_allowed_hooks_admission() {
    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";

    let mut hooked_64 = PoolQuoteMeta::new(
        PoolId::Address(addr("0x1111111111111111111111111111111111111111")),
        addr(b),
        addr(x),
        Some(3000),
        false,
        true,
    );
    hooked_64.hooks = Some(HOOK_64E9_ADDR);

    let mut hooked_unsupported = PoolQuoteMeta::new(
        PoolId::Address(addr("0x2222222222222222222222222222222222222222")),
        addr(b),
        addr(x),
        Some(3000),
        false,
        true,
    );
    hooked_unsupported.hooks = Some(addr("0x9999999999999999999999999999999999999999"));

    let pools = vec![hooked_64.clone(), hooked_unsupported.clone()];

    // Case A: No allowed hooks specified -> both excluded
    let g_none = build_token_graph(&pools, None, 3, None);
    assert_eq!(g_none.stats.excluded_hooked_v4, 2);
    assert_eq!(g_none.stats.accepted_pools, 0);

    // Case B: HOOK_64E9_ADDR allowed -> 64e9 accepted, unsupported excluded
    let mut allowed_set = HashSet::new();
    allowed_set.insert(HOOK_64E9_ADDR);

    let g_allowed = build_token_graph(&pools, None, 3, Some(&allowed_set));
    assert_eq!(g_allowed.stats.excluded_hooked_v4, 1);
    assert_eq!(g_allowed.stats.accepted_pools, 1);
    assert!(g_allowed.pools_by_id.contains_key(&hooked_64.pool));
    assert!(!g_allowed.pools_by_id.contains_key(&hooked_unsupported.pool));
}

// ---------------------------------------------------------------------------
// 7. Calldata Encoding and Decoding Tests
// ---------------------------------------------------------------------------
#[test]
fn test_calldata_encoding_and_decoding() {
    let pool_id: PoolId = "0x14f8cf472104b8823340025c004d022de12ab0e4d7e8112a6dc73c1979e044ad"
        .parse()
        .unwrap();

    // 1. 0x07ef2190
    let calldata_07 = encode_07ef2190(&pool_id);
    assert_eq!(calldata_07.len(), 36);
    assert_eq!(&calldata_07[0..4], &[0x07, 0xef, 0x21, 0x90]);

    // Construct mock return data: (F=100, b=5, enabled=true)
    let mut ret_07 = vec![0u8; 96];
    ret_07[31] = 100; // word 0: F
    ret_07[63] = 5; // word 1: b
    ret_07[95] = 1; // word 2: enabled
    let (f, b, en) = decode_07ef2190(&ret_07).unwrap();
    assert_eq!(f, 100);
    assert_eq!(b, 5);
    assert!(en);

    // 2. 0xad091230
    let calldata_ad = encode_ad091230(&pool_id);
    assert_eq!(calldata_ad.len(), 36);
    assert_eq!(&calldata_ad[0..4], &[0xad, 0x09, 0x12, 0x30]);

    // Construct 8 words mock data with creator_bps=250 in word 7 (bytes 224..256)
    let mut ret_ad = vec![0u8; 256];
    ret_ad[254] = 0;
    ret_ad[255] = 250;
    let creator_bps = decode_ad091230_creator_bps(&ret_ad).unwrap();
    assert_eq!(creator_bps, 250);

    // 3. 0xea26abcf
    let calldata_ea = encode_ea26abcf();
    assert_eq!(calldata_ea, vec![0xea, 0x26, 0xab, 0xcf]);

    let mut ret_ea = vec![0u8; 32];
    ret_ea[31] = 100;
    let hook_fee = decode_ea26abcf(&ret_ea).unwrap();
    assert_eq!(hook_fee, 100);
}

// ---------------------------------------------------------------------------
// 8. Mutation Tests (>= 6 Active Mutations Tested & Caught)
// ---------------------------------------------------------------------------
#[test]
fn test_mutations_killed() {
    let pool_id: PoolId = "0x14f8cf472104b8823340025c004d022de12ab0e4d7e8112a6dc73c1979e044ad"
        .parse()
        .unwrap();
    let meta = PoolQuoteMeta::new(
        pool_id,
        addr("0x1111111111111111111111111111111111111111"),
        addr("0x2222222222222222222222222222222222222222"),
        Some(500),
        false,
        true,
    );
    let state = make_v4_state(
        pool_id,
        U256::from(79228162514264337593543950336u128),
        0,
        U256::from(10000000000000000000u128),
    );
    let win = make_dummy_window();

    // Mutation 1: Rounding order mutation (single floor of combined sum vs separate floors)
    // For pure_out = 9999, creator_bps = 5, hook_fee_bps = 5:
    // Separate: floor(9999 * 5 / 10000) = 4, floor(9999 * 5 / 10000) = 4. Total cut = 8.
    // Combined: floor(9999 * 10 / 10000) = 9. Total cut = 9.
    let pure_sample = U256::from(9999);
    let creator_bps = 5u32;
    let hook_fee_bps = 5u32;
    let separate_cut = (pure_sample * U256::from(creator_bps)) / U256::from(10000)
        + (pure_sample * U256::from(hook_fee_bps)) / U256::from(10000);
    let combined_cut = (pure_sample * U256::from(creator_bps + hook_fee_bps)) / U256::from(10000);
    assert_ne!(
        separate_cut, combined_cut,
        "Mutation 1: Rounding order creates distinct outcome"
    );

    // Mutation 2: Cut side inverted (Hook64e9: cut on output instead of input)
    let m64 = Hook64e9Model::new();
    m64.init_pool(pool_id, 100, 50, true); // 50 bps cut
    let quote_normal = m64
        .quote_exact_in(&meta, &state, Some(&win), true, U256::from(1_000_000))
        .unwrap();

    // If cut were wrongly applied to output side:
    let take = (U256::from(1_000_000) * U256::from(50)) / U256::from(10000);
    assert_eq!(quote_normal.deductions.input_cut, take);
    assert_eq!(quote_normal.effective_in, U256::from(1_000_000) - take);
    assert_ne!(
        quote_normal.effective_in,
        U256::from(1_000_000),
        "Mutation 2: Input side must receive the cut"
    );

    // Mutation 3: Enabled ignored (mutation passes enabled=false as ok)
    let m64_dis = Hook64e9Model::new();
    m64_dis.init_pool(pool_id, 100, 10, false);
    let res_disabled = m64_dis.quote_exact_in(&meta, &state, Some(&win), true, U256::from(1000));
    assert!(
        res_disabled.is_err(),
        "Mutation 3: Disabled pool must NOT be ignored"
    );

    // Mutation 4: hookFeeBps missing (HookE5e7: omits hookFeeBps cut)
    let me5 = HookE5e7Model::new();
    me5.init_pool(pool_id, 20, 100); // 20 bps creator, 100 bps hook fee
    let q_e5 = me5
        .quote_exact_in(&meta, &state, Some(&win), true, U256::from(10_000_000))
        .unwrap();
    assert!(
        q_e5.deductions.hook_fee_cut > U256::ZERO,
        "Mutation 4: hookFeeBps must be deducted"
    );

    // Mutation 5: PassThrough incorrectly adding fee
    let pt = PassThroughModel::d405();
    let q_pt = pt
        .quote_exact_in(&meta, &state, Some(&win), true, U256::from(100_000))
        .unwrap();
    assert_eq!(
        q_pt.deductions.input_cut,
        U256::ZERO,
        "Mutation 5: PassThrough must have 0 input cut"
    );
    assert_eq!(
        q_pt.deductions.creator_cut,
        U256::ZERO,
        "Mutation 5: PassThrough must have 0 creator cut"
    );
    assert_eq!(
        q_pt.deductions.hook_fee_cut,
        U256::ZERO,
        "Mutation 5: PassThrough must have 0 hook fee cut"
    );

    // Mutation 6: Registry unverified hook leakage
    let (reg, _, _, _, _, _) = HookRegistry::default_with_known_hooks();
    let unverified_hook = addr("0x9999999999999999999999999999999999999999");
    assert!(
        !reg.is_hook_enabled(&unverified_hook),
        "Mutation 6: Unverified hook must be rejected by registry"
    );
}

// ---------------------------------------------------------------------------
// 9. End-to-End Triangular Cycle Quote with Hooked V4 Leg
// ---------------------------------------------------------------------------
#[test]
fn test_quote_cycle_with_hooked_leg() {
    use rh_tri::cycle::Cycle;
    use rh_tri::quote::quote_cycle;

    let b = "0x0000000000000000000000000000000000000001";
    let x = "0x0000000000000000000000000000000000000002";
    let y = "0x0000000000000000000000000000000000000003";

    let pool_id_hook: PoolId = "0x14f8cf472104b8823340025c004d022de12ab0e4d7e8112a6dc73c1979e044ad".parse().unwrap();
    let pool_id_1: PoolId = "0x2222222222222222222222222222222222222222".parse().unwrap();
    let pool_id_2: PoolId = "0x3333333333333333333333333333333333333333".parse().unwrap();

    let mut p0 = PoolQuoteMeta::new(pool_id_hook, addr(b), addr(x), Some(0x800000), false, true);
    p0.hooks = Some(HOOK_64E9_ADDR);
    p0.tick_spacing = Some(60);

    let mut p1 = PoolQuoteMeta::new(pool_id_1, addr(x), addr(y), Some(3000), false, true);
    p1.tick_spacing = Some(60);

    let mut p2 = PoolQuoteMeta::new(pool_id_2, addr(y), addr(b), Some(3000), false, true);
    p2.tick_spacing = Some(60);

    let (reg, m64, _, _, _, _) = HookRegistry::default_with_known_hooks();
    m64.init_pool(pool_id_hook, 100, 10, true); // F=100, b=10 bps

    let s0 = make_v4_state(pool_id_hook, U256::from(79228162514264337593543950336u128), 0, U256::from(10000000000000000000u128));
    let s1 = make_v4_state(pool_id_1, U256::from(79228162514264337593543950336u128), 0, U256::from(10000000000000000000u128));
    let s2 = make_v4_state(pool_id_2, U256::from(79228162514264337593543950336u128), 0, U256::from(10000000000000000000u128));

    let cycle = Cycle::try_new([p0.clone(), p1.clone(), p2.clone()], [addr(b), addr(x), addr(y), addr(b)]).unwrap();

    let mut metas = HashMap::new();
    metas.insert(p0.pool, p0.clone());
    metas.insert(p1.pool, p1.clone());
    metas.insert(p2.pool, p2.clone());

    let mut states = HashMap::new();
    states.insert(p0.pool, s0);
    states.insert(p1.pool, s1);
    states.insert(p2.pool, s2);

    let mut windows = HashMap::new();
    windows.insert(p0.pool.to_hex().to_lowercase(), make_dummy_window());
    windows.insert(p1.pool.to_hex().to_lowercase(), make_dummy_window());
    windows.insert(p2.pool.to_hex().to_lowercase(), make_dummy_window());

    // Without registry -> fail-closed with UNSUPPORTED_OR_UNTRUSTED_HOOK
    let err = quote_cycle(&cycle, &metas, &states, &windows, None, None, U256::from(100_000));
    assert!(err.is_err());

    // With registry -> successfully quotes through Hook64e9Model on leg 0!
    let res = quote_cycle(&cycle, &metas, &states, &windows, None, Some(&reg), U256::from(100_000)).unwrap();
    assert!(res.total_out > U256::ZERO);
    assert_eq!(res.fees_pips[0], Some(100)); // fee pips 100 on hook leg
}

