//! Pool price and state tracking from raw EVM logs.
//! Bit-exact port of `tools/shadow/amm_state.py` and referenced `tools/radar_full_scanner.py` helpers.

use crate::types::{
    c_pow, decode_i256_to_i32, normalize_token_addr, u256_div_to_f64, u256_to_f64, LogRef,
    PoolId, PoolMeta, Venue, VenueKind,
};
use ruint::aliases::U256;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;

pub const V2_SYNC_TOPIC: [u8; 32] = [
    0x1c, 0x41, 0x1e, 0x9a, 0x96, 0xe0, 0x71, 0x24, 0x1c, 0x2f, 0x21, 0xf7, 0x72, 0x6b, 0x17,
    0xae, 0x89, 0xe3, 0xca, 0xb4, 0xc7, 0x8b, 0xe5, 0x0e, 0x06, 0x2b, 0x03, 0xa9, 0xff, 0xfb,
    0xba, 0xd1,
];

pub const V2_SWAP_TOPIC: [u8; 32] = [
    0xd7, 0x8a, 0xd9, 0x5f, 0xa4, 0x6c, 0x99, 0x4b, 0x65, 0x51, 0xd0, 0xda, 0x85, 0xfc, 0x27,
    0x5f, 0xe6, 0x13, 0xce, 0x37, 0x65, 0x7f, 0xb8, 0xd5, 0xe3, 0xd1, 0x30, 0x84, 0x01, 0x59,
    0xd8, 0x22,
];

pub const V3_SWAP_TOPICS: [[u8; 32]; 2] = [
    [
        0xc4, 0x20, 0x79, 0xf9, 0x4a, 0x63, 0x50, 0xd7, 0xe6, 0x23, 0x5f, 0x29, 0x17, 0x49, 0x24,
        0xf9, 0x28, 0xcc, 0x2a, 0xc8, 0x18, 0xeb, 0x64, 0xfe, 0xd8, 0x00, 0x4e, 0x11, 0x5f, 0xbc,
        0xca, 0x67,
    ],
    [
        0x19, 0xb4, 0x72, 0x79, 0x25, 0x6b, 0x2a, 0x23, 0xa1, 0x66, 0x5c, 0x81, 0x0c, 0x8d, 0x55,
        0xa1, 0x75, 0x89, 0x40, 0xee, 0x09, 0x37, 0x7d, 0x4f, 0x8d, 0x26, 0x49, 0x7a, 0x35, 0x77,
        0xdc, 0x83,
    ],
];

pub const V4_SWAP_TOPIC: [u8; 32] = [
    0x40, 0xe9, 0xce, 0xcb, 0x9f, 0x5f, 0x1f, 0x1c, 0x5b, 0x9c, 0x97, 0xde, 0xc2, 0x91, 0x7b,
    0x7e, 0xe9, 0x2e, 0x57, 0xba, 0x55, 0x63, 0x70, 0x8d, 0xac, 0xa9, 0x4d, 0xd8, 0x4a, 0xd7,
    0x11, 0x2f,
];

// Constants for sqrtPrice bounds check:
// 4295128740 < sqrt_p < 1461446703485210103287273052203988822378723970341
const MIN_SQRT_P_BOUND: u64 = 4295128740;
// 1461446703485210103287273052203988822378723970341 = 2^160 - 2^32 approx
// In hex: 0xfffd8963efd1fc6a506488495d951d5263988d25
const MAX_SQRT_P_BOUND: U256 = U256::from_limbs([
    0x5d95_1d52_6398_8d25,
    0xefd1_fc6a_5064_8849,
    0xfffd_8963,
    0,
]);

// 2^96 as f64: exact power of 2
const TWO_96_F64: f64 = 79228162514264337593543950336.0;

/// Returns venue kind or None if topic0 is unrecognized.
#[inline]
pub fn classify_log_venue(log: &LogRef) -> Option<VenueKind> {
    if log.topics.is_empty() {
        return None;
    }
    let t0 = &log.topics[0];
    if t0 == &V2_SYNC_TOPIC {
        Some(VenueKind::V2Sync)
    } else if t0 == &V2_SWAP_TOPIC {
        Some(VenueKind::V2Swap)
    } else if t0 == &V3_SWAP_TOPICS[0] || t0 == &V3_SWAP_TOPICS[1] {
        Some(VenueKind::V3)
    } else if t0 == &V4_SWAP_TOPIC {
        Some(VenueKind::V4)
    } else {
        None
    }
}

/// Latest known state for one pool, updated from raw EVM logs.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct PoolState {
    pub pool: PoolId,
    pub venue: Venue,
    pub pair: ([u8; 20], [u8; 20]),
    pub price: f64,
    pub block_number: u64,
    pub tx_hash: Option<[u8; 32]>,
    pub log_index: Option<u64>,
    pub updated_local_monotonic_ns: u64,
    pub updated_wall_utc: f64,
    pub reserve0: Option<U256>,
    pub reserve1: Option<U256>,
    pub sqrt_price_x96: Option<U256>,
    pub liquidity: Option<U256>,
    pub tick: Option<i32>,
    pub logs_in_block: u64,
    pub block_to_local_latency_ms: Option<f64>,
    pub update_count: u64,
    pub tx_index: Option<u64>,
    pub v4_swap_fee_zfo: Option<u32>,
    pub v4_swap_fee_ofz: Option<u32>,
    pub reserve_source_tx: Option<[u8; 32]>,
    pub reserve_source_log_index: Option<u64>,
    pub reserve_source_block: Option<u64>,
}

pub type BlockTimeEstimator = Box<dyn Fn(u64) -> Option<f64> + Send + Sync>;

/// In-memory store of pool states, updated one log at a time.
pub struct PoolStateStore {
    pub pool_meta: HashMap<PoolId, PoolMeta>,
    pub states: HashMap<PoolId, PoolState>,
    pub last_seen_block: Option<u64>,
    pub skipped_unknown_pool: u64,
    pub skipped_undecodable: u64,
    pub skipped_stale_out_of_order: u64,
    pub inherit_v2_swap_reserves: bool,
    block_time_estimator: Option<BlockTimeEstimator>,
}

impl PoolStateStore {
    pub fn new(pool_meta: HashMap<PoolId, PoolMeta>) -> Self {
        Self {
            pool_meta,
            states: HashMap::new(),
            last_seen_block: None,
            skipped_unknown_pool: 0,
            skipped_undecodable: 0,
            skipped_stale_out_of_order: 0,
            inherit_v2_swap_reserves: true,
            block_time_estimator: None,
        }
    }

    pub fn with_estimator(
        pool_meta: HashMap<PoolId, PoolMeta>,
        block_time_estimator: Option<BlockTimeEstimator>,
    ) -> Self {
        Self {
            pool_meta,
            states: HashMap::new(),
            last_seen_block: None,
            skipped_unknown_pool: 0,
            skipped_undecodable: 0,
            skipped_stale_out_of_order: 0,
            inherit_v2_swap_reserves: true,
            block_time_estimator,
        }
    }

    /// Resolves V4 pool ID from topics[1].
    #[inline]
    fn resolve_v4_pool(&self, pool_id_topic: &[u8; 32]) -> Option<PoolId> {
        let key = PoolId::V4(*pool_id_topic);
        if self.pool_meta.contains_key(&key) {
            Some(key)
        } else {
            None
        }
    }

    /// Applies one raw EVM log with an explicit wall clock UTC timestamp.
    pub fn update_from_log_with_wall(
        &mut self,
        log: &LogRef,
        received_monotonic_ns: u64,
        wall_utc: f64,
    ) -> Option<&PoolState> {
        let venue_kind = match classify_log_venue(log) {
            Some(vk) => vk,
            None => {
                self.skipped_undecodable += 1;
                return None;
            }
        };

        let pool_id = match venue_kind {
            VenueKind::V4 => {
                if log.topics.len() < 3 || log.data.len() < 192 {
                    self.skipped_undecodable += 1;
                    return None;
                }
                match self.resolve_v4_pool(&log.topics[1]) {
                    Some(pid) => pid,
                    None => {
                        self.skipped_unknown_pool += 1;
                        return None;
                    }
                }
            }
            _ => {
                let pid = PoolId::Address(log.address);
                if !self.pool_meta.contains_key(&pid) {
                    self.skipped_unknown_pool += 1;
                    return None;
                }
                pid
            }
        };

        let meta = match self.pool_meta.get(&pool_id) {
            Some(m) => m,
            None => {
                self.skipped_unknown_pool += 1;
                return None;
            }
        };

        let pair = (
            normalize_token_addr(meta.token0),
            normalize_token_addr(meta.token1),
        );

        let price = match self.parse_price(log, venue_kind, meta, pair) {
            Some(p) => p,
            None => {
                self.skipped_undecodable += 1;
                return None;
            }
        };

        let block_number = log.block;
        let log_index = log.log_index;
        let prev = self.states.get(&pool_id).cloned();
        let prev_count = prev.as_ref().map_or(0, |p| p.update_count);

        // Monotonic guard: (block_number, log_index) must be strictly greater than prev
        if let Some(ref p) = prev {
            let prev_idx = p.log_index.map_or(-1i128, |idx| idx as i128);
            let new_idx = log_index as i128;
            if (block_number as i128, new_idx) <= (p.block_number as i128, prev_idx) {
                self.skipped_stale_out_of_order += 1;
                return None;
            }
        }

        let logs_in_block = if let Some(ref p) = prev {
            if p.block_number == block_number {
                p.logs_in_block + 1
            } else {
                1
            }
        } else {
            1
        };

        let tx_hash = if log.tx_hash != [0u8; 32] {
            Some(log.tx_hash)
        } else {
            None
        };

        let mut state = PoolState {
            pool: pool_id,
            venue: match venue_kind {
                VenueKind::V2Sync | VenueKind::V2Swap => Venue::V2,
                VenueKind::V3 => Venue::V3,
                VenueKind::V4 => Venue::V4,
            },
            pair,
            price,
            block_number,
            tx_hash,
            log_index: Some(log_index),
            updated_local_monotonic_ns: received_monotonic_ns,
            updated_wall_utc: wall_utc,
            reserve0: None,
            reserve1: None,
            sqrt_price_x96: None,
            liquidity: None,
            tick: None,
            logs_in_block,
            block_to_local_latency_ms: None,
            update_count: prev_count + 1,
            tx_index: Some(log.tx_index),
            v4_swap_fee_zfo: prev.as_ref().and_then(|p| p.v4_swap_fee_zfo),
            v4_swap_fee_ofz: prev.as_ref().and_then(|p| p.v4_swap_fee_ofz),
            reserve_source_tx: None,
            reserve_source_log_index: None,
            reserve_source_block: None,
        };

        match venue_kind {
            VenueKind::V2Sync => {
                if log.data.len() >= 64 {
                    let r0 = U256::from_be_slice(&log.data[0..32]);
                    let r1 = U256::from_be_slice(&log.data[32..64]);
                    state.reserve0 = Some(r0);
                    state.reserve1 = Some(r1);
                    state.reserve_source_tx = state.tx_hash;
                    state.reserve_source_log_index = state.log_index;
                    state.reserve_source_block = Some(state.block_number);
                }
            }
            VenueKind::V2Swap => {
                let tx_h = state.tx_hash;
                let can_inherit = self.inherit_v2_swap_reserves
                    && prev.as_ref().is_some_and(|p| {
                        p.reserve_source_tx.is_some()
                            && p.reserve_source_tx == tx_h
                            && p.reserve_source_block == Some(block_number)
                            && p.block_number == block_number
                            && p.reserve_source_log_index.is_some()
                            && p.reserve_source_log_index.unwrap() < log_index
                            && p.reserve0.is_some()
                            && p.reserve1.is_some()
                    });

                if can_inherit {
                    let p = prev.as_ref().unwrap();
                    state.reserve0 = p.reserve0;
                    state.reserve1 = p.reserve1;
                    state.reserve_source_tx = p.reserve_source_tx;
                    state.reserve_source_log_index = p.reserve_source_log_index;
                    state.reserve_source_block = p.reserve_source_block;
                } else {
                    state.reserve0 = None;
                    state.reserve1 = None;
                }
            }
            VenueKind::V3 => {
                if log.data.len() >= 96 {
                    state.sqrt_price_x96 = Some(U256::from_be_slice(&log.data[64..96]));
                }
                if log.data.len() >= 128 {
                    state.liquidity = Some(U256::from_be_slice(&log.data[96..128]));
                }
                if log.data.len() >= 160 {
                    state.tick = Some(decode_i256_to_i32(&log.data[128..160]));
                }
            }
            VenueKind::V4 => {
                state.sqrt_price_x96 = Some(U256::from_be_slice(&log.data[64..96]));
                state.liquidity = Some(U256::from_be_slice(&log.data[96..128]));
                state.tick = Some(decode_i256_to_i32(&log.data[128..160]));

                let fee_raw = U256::from_be_slice(&log.data[160..192]);
                let fee = fee_raw.as_limbs()[0] as u32;
                if fee < 1_000_000 {
                    let amount0_neg = (log.data[0] & 0x80) != 0;
                    let amount0_pos = !amount0_neg && log.data[0..32].iter().any(|&b| b != 0);
                    let amount1_neg = (log.data[32] & 0x80) != 0;
                    if amount0_neg {
                        state.v4_swap_fee_zfo = Some(fee);
                    } else if amount0_pos && amount1_neg {
                        state.v4_swap_fee_ofz = Some(fee);
                    }
                }
            }
        }

        if let Some(estimator) = &self.block_time_estimator {
            if block_number > 0 {
                if let Some(est_ts) = estimator(block_number) {
                    state.block_to_local_latency_ms = Some((wall_utc - est_ts) * 1000.0);
                }
            }
        }

        self.states.insert(pool_id, state);
        if self.last_seen_block.is_none_or(|b| block_number > b) {
            self.last_seen_block = Some(block_number);
        }

        self.states.get(&pool_id)
    }

    /// Applies one raw EVM log using 0.0 as default wall clock (deterministic).
    pub fn update_from_log(
        &mut self,
        log: &LogRef,
        received_monotonic_ns: u64,
    ) -> Option<&PoolState> {
        self.update_from_log_with_wall(log, received_monotonic_ns, 0.0)
    }

    /// Parses midprice from an EVM event log matching `tools.radar_full_scanner.parse_pool_price_from_log`.
    fn parse_price(
        &self,
        log: &LogRef,
        venue: VenueKind,
        meta: &PoolMeta,
        pair: ([u8; 20], [u8; 20]),
    ) -> Option<f64> {
        let norm_t0 = normalize_token_addr(meta.token0);
        let norm_t1 = normalize_token_addr(meta.token1);

        let raw_ratio = match venue {
            VenueKind::V4 => {
                if log.data.len() < 192 {
                    return None;
                }
                let sqrt_p = U256::from_be_slice(&log.data[64..96]);
                if sqrt_p > U256::from(MIN_SQRT_P_BOUND) && sqrt_p < MAX_SQRT_P_BOUND {
                    let ratio = u256_to_f64(sqrt_p) / TWO_96_F64;
                    Some(c_pow(ratio, 2.0))
                } else {
                    None
                }
            }
            VenueKind::V3 => {
                if log.data.len() < 96 {
                    return None;
                }
                let sqrt_p = U256::from_be_slice(&log.data[64..96]);
                if sqrt_p > U256::from(MIN_SQRT_P_BOUND) && sqrt_p < MAX_SQRT_P_BOUND {
                    let ratio = u256_to_f64(sqrt_p) / TWO_96_F64;
                    Some(c_pow(ratio, 2.0))
                } else {
                    None
                }
            }
            VenueKind::V2Sync => {
                if log.data.len() < 64 {
                    return None;
                }
                let r0 = U256::from_be_slice(&log.data[0..32]);
                let r1 = U256::from_be_slice(&log.data[32..64]);
                if !r0.is_zero() && !r1.is_zero() {
                    Some(u256_div_to_f64(r1, r0))
                } else {
                    None
                }
            }
            VenueKind::V2Swap => {
                if log.data.len() < 128 {
                    return None;
                }
                let a0_in = U256::from_be_slice(&log.data[0..32]);
                let a1_in = U256::from_be_slice(&log.data[32..64]);
                let a0_out = U256::from_be_slice(&log.data[64..96]);
                let a1_out = U256::from_be_slice(&log.data[96..128]);
                let a0 = if !a0_in.is_zero() { a0_in } else { a0_out };
                let a1 = if !a0_in.is_zero() { a1_out } else { a1_in };
                if !a0.is_zero() && !a1.is_zero() {
                    Some(u256_div_to_f64(a1, a0))
                } else {
                    None
                }
            }
        }?;

        if raw_ratio <= 0.0 {
            return None;
        }

        if norm_t0 == pair.0 && norm_t1 == pair.1 {
            Some(raw_ratio)
        } else if norm_t0 == pair.1 && norm_t1 == pair.0 {
            if raw_ratio > 0.0 {
                Some(1.0 / raw_ratio)
            } else {
                None
            }
        } else {
            None
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Python: `4295128740 < sqrt_p < 1461446703485210103287273052203988822378723970341`
    /// (both bounds exclusive). The upper bound must be the 160-bit value 0xfffd8963...8d25.
    #[test]
    fn max_sqrt_bound_is_the_python_constant() {
        let expected = U256::from_str_radix("1461446703485210103287273052203988822378723970341", 10).unwrap();
        assert_eq!(MAX_SQRT_P_BOUND, expected);
        assert_eq!(
            format!("{:x}", MAX_SQRT_P_BOUND),
            "fffd8963efd1fc6a506488495d951d5263988d25"
        );
        assert!(!(expected < MAX_SQRT_P_BOUND), "sqrt_p == bound must be rejected");
    }
}
