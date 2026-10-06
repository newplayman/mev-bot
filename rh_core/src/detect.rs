//! Two-pool mispricing detector.
//! Bit-exact port of `tools/shadow/detect.py`.

use crate::amm_state::PoolState;
use crate::types::PoolId;
use serde::{Deserialize, Serialize};

pub const MAX_EXCESS_BPS_DEFAULT: f64 = 50000.0;
pub const MIN_POOL_USD_VOLUME_DEFAULT: f64 = 1000.0;

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct MispriceSignal {
    pub pool_cheap: PoolId,
    pub pool_expensive: PoolId,
    pub pair: ([u8; 20], [u8; 20]),
    pub price_cheap: f64,
    pub price_expensive: f64,
    pub gap_bps: f64,
    pub hurdle_bps: f64,
    pub excess_bps: f64,
    pub fee_cheap_bps: f64,
    pub fee_expensive_bps: f64,
    pub usd_volume_cheap: f64,
    pub usd_volume_expensive: f64,
    pub block_number: u64,
    pub detected_local_monotonic_ns: u64,
    #[serde(default)]
    pub warmup: bool,
}

/// Applies two-pool mispricing judge matching `tools.shadow.detect.judge_pair`.
///
/// Returns None when:
/// - either price is <= 0 or NaN,
/// - excess_bps <= 0,
/// - excess_bps > max_excess_bps,
/// - min(volume_cheap, volume_expensive) < min_pool_usd_volume.
#[allow(clippy::too_many_arguments)]
pub fn judge_pair(
    state_a: &PoolState,
    state_b: &PoolState,
    fee_a_bps: f64,
    fee_b_bps: f64,
    usd_volume_a: f64,
    usd_volume_b: f64,
    max_excess_bps: f64,
    min_pool_usd_volume: f64,
) -> Option<MispriceSignal> {
    let p1 = state_a.price;
    let p2 = state_b.price;

    if p1.is_nan() || p2.is_nan() || p1 <= 0.0 || p2 <= 0.0 {
        return None;
    }

    let (expensive, cheap, fee_expensive, fee_cheap, vol_expensive, vol_cheap, p_expensive, p_cheap) =
        if p1 >= p2 {
            (
                state_a,
                state_b,
                fee_a_bps,
                fee_b_bps,
                usd_volume_a,
                usd_volume_b,
                p1,
                p2,
            )
        } else {
            (
                state_b,
                state_a,
                fee_b_bps,
                fee_a_bps,
                usd_volume_b,
                usd_volume_a,
                p2,
                p1,
            )
        };

    let gap_bps = (p_expensive - p_cheap) / p_cheap * 10000.0;
    let hurdle_bps = fee_cheap + fee_expensive;
    let excess_bps = gap_bps - hurdle_bps;

    if excess_bps <= 0.0 {
        return None;
    }
    if excess_bps > max_excess_bps {
        return None;
    }
    let min_vol = if vol_cheap < vol_expensive {
        vol_cheap
    } else {
        vol_expensive
    };
    if min_vol < min_pool_usd_volume {
        return None;
    }

    let block_number = state_a.block_number.max(state_b.block_number);
    let detected_ns = state_a
        .updated_local_monotonic_ns
        .max(state_b.updated_local_monotonic_ns);

    Some(MispriceSignal {
        pool_cheap: cheap.pool,
        pool_expensive: expensive.pool,
        pair: state_a.pair,
        price_cheap: p_cheap,
        price_expensive: p_expensive,
        gap_bps,
        hurdle_bps,
        excess_bps,
        fee_cheap_bps: fee_cheap,
        fee_expensive_bps: fee_expensive,
        usd_volume_cheap: vol_cheap,
        usd_volume_expensive: vol_expensive,
        block_number,
        detected_local_monotonic_ns: detected_ns,
        warmup: false,
    })
}
