//! Minimal read-only LocalTickWindow and tick math helpers.

use crate::types::Clock;
use rh_fastpath::tickmath::{MAX_TICK, MIN_TICK};
use ruint::aliases::U256;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Clamps window bounds to valid [MIN_TICK, MAX_TICK], aligned to tickSpacing.
pub fn clamp_tick_window(raw_min: i32, raw_max: i32, tick_spacing: i32) -> (i32, i32) {
    let ts = 1.max(tick_spacing);
    // min_bound = -((-MIN_TICK) // ts) * ts
    let min_bound = -((-MIN_TICK).div_euclid(ts)) * ts;
    let max_bound = (MAX_TICK.div_euclid(ts)) * ts;
    (raw_min.max(min_bound), raw_max.min(max_bound))
}

/// Minimal read-only part of `LocalTickWindow` that local quoting reads.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct LocalTickWindow {
    pub ticks: BTreeMap<i32, i128>,
    pub min_observed_tick: i32,
    pub max_observed_tick: i32,
    pub tick_spacing: i32,
    pub fee_pips: u32,
    pub initialized: bool,
    pub last_refresh_block: Option<u64>,
    pub last_refresh_monotonic_ns: Option<u64>,
    pub init_reason: String,
    pub sqrt_price_x96: Option<U256>,
    pub tick: Option<i32>,
    pub liquidity: Option<U256>,
    pub bootstrap_calls: u64,
    pub pinned_block: Option<u64>,
    pub applied_event_max_block: u64,
    pub v4_protocol_fee: Option<u32>,
    pub v4_lp_fee: Option<u32>,
    pub onchain_fee_pips: Option<u32>,
    pub onchain_fee_margin_pips: i32,
    pub onchain_fee_attempted: bool,
    pub onchain_fee_required: bool,
    pub fee_last_confirmed_monotonic_ns: Option<u64>,
    pub fee_source: String,
    pub revision: u64,
}

impl Default for LocalTickWindow {
    fn default() -> Self {
        Self {
            ticks: BTreeMap::new(),
            min_observed_tick: 0,
            max_observed_tick: 0,
            tick_spacing: 1,
            fee_pips: 0,
            initialized: false,
            last_refresh_block: None,
            last_refresh_monotonic_ns: None,
            init_reason: String::new(),
            sqrt_price_x96: None,
            tick: None,
            liquidity: None,
            bootstrap_calls: 0,
            pinned_block: None,
            applied_event_max_block: 0,
            v4_protocol_fee: None,
            v4_lp_fee: None,
            onchain_fee_pips: None,
            onchain_fee_margin_pips: 0,
            onchain_fee_attempted: false,
            onchain_fee_required: false,
            fee_last_confirmed_monotonic_ns: None,
            fee_source: "onchain_fee()".to_string(),
            revision: 0,
        }
    }
}

impl LocalTickWindow {
    #[inline]
    pub fn effective_onchain_fee_pips(&self) -> Option<i32> {
        self.onchain_fee_pips
            .map(|f| f as i32 + self.onchain_fee_margin_pips)
    }

    pub fn provenance(&self, clock: &dyn Clock) -> (Option<u64>, Option<f64>, Option<bool>) {
        let age = self.last_refresh_monotonic_ns.map(|ns| {
            let now = clock.monotonic_ns();
            let diff = if now >= ns {
                (now - ns) as f64
            } else {
                -((ns - now) as f64)
            };
            let v = diff / 1e9;
            (v * 1000.0).round_ties_even() / 1000.0
        });
        (
            self.last_refresh_block,
            age,
            Some(self.pinned_block.is_some() && self.pinned_block.unwrap() > 0),
        )
    }
}
