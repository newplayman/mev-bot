//! `leg_tick_spans` (record-all only): hand-built V3 windows, expected words derived by hand.

use rh_core::amm_state::PoolState;
use rh_core::types::Venue;
use rh_core::V2FeeTable;
use rh_quote::types::{PoolQuoteMeta, QuoteResult};
use rh_quote::LocalTickWindow;
use rh_replay::census::{leg_tick_spans, word_of_tick};
use rh_replay::types::PoolId;
use ruint::aliases::U256;
use std::collections::{BTreeMap, HashMap};

const T_A: [u8; 20] = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1]; // base
const T_Q: [u8; 20] = [0x0b, 0xd7, 0xd3, 0x08, 0xf8, 0xe1, 0x63, 0x9f, 0xab, 0x98, 0x8d, 0xf1, 0x8a, 0x80, 0x11, 0xf4, 0x1e, 0xac, 0xad, 0x73]; // WETH, quote
const V3: [u8; 20] = [0x33; 20];
const V2: [u8; 20] = [0x22; 20];
const VERIFIED_FACTORY: [u8; 20] = [
    0x8b, 0xce, 0xaa, 0x40, 0xb9, 0xac, 0xdf, 0xae, 0xdf, 0x85, 0xad, 0xf4, 0xff, 0x01, 0xf5, 0xad, 0x65, 0x17, 0x93, 0x7f,
];

fn e18(n: u64) -> U256 {
    U256::from(n) * U256::from(10u64).pow(U256::from(18u64))
}

fn st(pool: PoolId, venue: Venue, tick: Option<i32>, sqrt: Option<U256>) -> PoolState {
    PoolState {
        pool,
        venue,
        pair: (T_A, T_Q),
        price: 1.0,
        block_number: 1,
        tx_hash: None,
        log_index: Some(1),
        updated_local_monotonic_ns: 0,
        updated_wall_utc: 0.0,
        reserve0: if venue == Venue::V2 { Some(e18(1_000_000)) } else { None },
        reserve1: if venue == Venue::V2 { Some(e18(1_000_000)) } else { None },
        sqrt_price_x96: sqrt,
        liquidity: if venue == Venue::V2 { None } else { Some(e18(1)) },
        tick,
        logs_in_block: 1,
        block_to_local_latency_ms: None,
        update_count: 1,
        tx_index: None,
        v4_swap_fee_zfo: None,
        v4_swap_fee_ofz: None,
        reserve_source_tx: None,
        reserve_source_log_index: None,
        reserve_source_block: None,
    }
}

fn meta(pool: PoolId, v3: bool, token0: [u8; 20], token1: [u8; 20]) -> PoolQuoteMeta {
    PoolQuoteMeta {
        pool,
        token0,
        token1,
        fee: if v3 { Some(500) } else { None },
        is_v2: !v3,
        is_v3: v3,
        is_v4: false,
        tick_spacing: if v3 { Some(60) } else { None },
        hooks: None,
        factory: if v3 { None } else { Some(VERIFIED_FACTORY) },
        usd_volume: Some(1e5),
        hook_tier: None,
        hook_model: None,
    }
}

fn window() -> LocalTickWindow {
    let ticks: BTreeMap<i32, i128> = [(-600, 1_000_000_000_000_000_000i128), (600, -1_000_000_000_000_000_000i128)].into_iter().collect();
    LocalTickWindow {
        ticks,
        min_observed_tick: -6000,
        max_observed_tick: 6000,
        tick_spacing: 60,
        fee_pips: 500,
        initialized: true,
        ..Default::default()
    }
}

fn run(start_tick: i32, zero_for_one: bool, amount: U256) -> serde_json::Value {
    let v3 = PoolId::Address(V3);
    let v2 = PoolId::Address(V2);
    // zero_for_one => token_in is token0: make the quote token the V3 token0
    let (t0, t1) = if zero_for_one { (T_Q, T_A) } else { (T_A, T_Q) };
    let sqrt = rh_fastpath::tickmath::get_sqrt_ratio_at_tick(start_tick).unwrap();
    let mut states = HashMap::new();
    states.insert(v3, st(v3, Venue::V3, Some(start_tick), Some(sqrt)));
    states.insert(v2, st(v2, Venue::V2, None, None));
    let mut windows = HashMap::new();
    windows.insert(rh_replay::pipeline::pid_key(&v3), window());
    let m3 = meta(v3, true, t0, t1);
    let m2 = meta(v2, false, T_A, T_Q);
    let q = QuoteResult {
        ok: true,
        size_quote_units: amount,
        direction: 1, // leg 1 = cheap = the V3 pool
        tok_quote: T_Q,
        tok_base: T_A,
        ..Default::default()
    };
    let table = V2FeeTable::default_table();
    let spans = leg_tick_spans(&q, &m3, &m2, &states, &windows, Some(&table), false);
    serde_json::Value::Array(spans)
}

#[test]
fn word_of_tick_floors_negative_compressed_ticks() {
    assert_eq!(word_of_tick(-30, 60), -1); // floor(-0.5) = -1 ; truncation would give 0
    assert_eq!(word_of_tick(-1, 1), -1);
    assert_eq!(word_of_tick(0, 60), 0);
    assert_eq!(word_of_tick(15359, 60), 0); // compressed 255
    assert_eq!(word_of_tick(15360, 60), 1); // compressed 256
    assert_eq!(word_of_tick(-15360, 60), -1); // compressed -256
    assert_eq!(word_of_tick(-15361, 60), -2); // compressed -257
}

#[test]
fn swap_up_across_negative_to_positive_word_boundary() {
    // Start tick -30 (compressed floor(-30/60) = -1 -> word -1). 1e16 token1 in, L = 1e18, fee 500 pips:
    // sqrt_end = sqrt_start + 1e16*(1-0.0005)/1e18; tick_end = floor(log(sqrt_end^2)/log(1.0001)) = 169
    // (hand computation, no initialized tick in (-600, 600) is crossed) -> compressed 2 -> word 0.
    let spans = run(-30, false, U256::from(10_000_000_000_000_000u64));
    let a = spans.as_array().unwrap();
    assert_eq!(a.len(), 1, "V2 leg must be omitted: {spans}");
    let s = &a[0];
    assert_eq!(s["pool"], format!("0x{}", "33".repeat(20)));
    assert_eq!(s["tick_start"], -30);
    assert_eq!(s["tick_end"], 169);
    assert_eq!(s["tick_spacing"], 60);
    assert_eq!(s["word_start"], -1);
    assert_eq!(s["word_end"], 0);
}

#[test]
fn swap_down_from_positive_into_negative_word() {
    // Start tick 30 (word 0). 2e15 token0 in: sqrt_end = L*sqrt_start/(L + dx*sqrt_start) -> tick_end = floor(-10.0020) = -11
    // -> compressed floor(-11/60) = -1 -> word -1 (truncation toward zero would say word 0).
    let spans = run(30, true, U256::from(2_000_000_000_000_000u64));
    let s = &spans.as_array().unwrap()[0];
    assert_eq!(s["tick_start"], 30);
    assert_eq!(s["tick_end"], -11);
    assert_eq!(s["word_start"], 0);
    assert_eq!(s["word_end"], -1);
}
