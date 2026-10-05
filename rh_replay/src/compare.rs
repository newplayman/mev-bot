use crate::types::{
    format_address, format_b256, parse_u64_flexible, MismatchCategory, MismatchEntry, OracleSignal,
    RuntimeWatchlist,
};
use rh_core::amm_state::PoolState;
use rh_core::detect::MispriceSignal;
use rh_core::types::parse_hex_float;
use std::collections::HashMap;

pub const RAMSES_V3_FEE_ADJUSTMENT_TOPIC: [u8; 32] = [
    0x0c, 0xba, 0x87, 0x18, 0x90, 0x55, 0xd3, 0xb5, 0xab, 0x05, 0xc9, 0x6f, 0xbd, 0x64, 0x1b,
    0xc7, 0x66, 0x57, 0x6c, 0x9e, 0x7c, 0xf0, 0xd1, 0x95, 0xbd, 0xfb, 0x58, 0xa0, 0xc6, 0xa6,
    0xdf, 0x24,
];

pub const V3_MINT_TOPIC: [u8; 32] = [
    0x7a, 0x53, 0x08, 0x0b, 0xa4, 0x14, 0x15, 0x8b, 0xe7, 0xec, 0x69, 0xb9, 0x87, 0xb5, 0xfb,
    0x7d, 0x07, 0xde, 0xe1, 0x01, 0xfe, 0x85, 0x48, 0x8f, 0x08, 0x53, 0xae, 0x16, 0x23, 0x9d,
    0x0b, 0xde,
];

pub const V3_BURN_TOPIC: [u8; 32] = [
    0x0c, 0x39, 0x6c, 0xd9, 0x89, 0xa3, 0x9f, 0x44, 0x59, 0xb5, 0xfa, 0x1a, 0xed, 0x6a, 0x9a,
    0x8d, 0xcd, 0xbc, 0x45, 0x90, 0x8a, 0xcf, 0xd6, 0x7e, 0x02, 0x8c, 0xd5, 0x68, 0xda, 0x98,
    0x98, 0x2c,
];

pub const V4_MODIFY_LIQUIDITY_TOPIC: [u8; 32] = [
    0xf2, 0x08, 0xf4, 0x91, 0x27, 0x82, 0xfd, 0x25, 0xc7, 0xf1, 0x14, 0xca, 0x37, 0x23, 0xa2,
    0xd5, 0xdd, 0x6f, 0x3b, 0xcc, 0x3a, 0xc8, 0xdb, 0x5a, 0xf6, 0x3b, 0xaa, 0x85, 0xf7, 0x11,
    0xd5, 0xec,
];

#[inline]
pub fn is_fee_or_liquidity_topic(topic: &[u8; 32]) -> bool {
    topic == &RAMSES_V3_FEE_ADJUSTMENT_TOPIC
        || topic == &V3_MINT_TOPIC
        || topic == &V3_BURN_TOPIC
        || topic == &V4_MODIFY_LIQUIDITY_TOPIC
}

/// Checks whether two f64 values differ by at most 1 ULP.
pub fn is_1_ulp_diff(a: f64, b: f64) -> bool {
    let bits_a = a.to_bits();
    let bits_b = b.to_bits();
    if bits_a == bits_b {
        return true;
    }
    // Signs must match
    if (bits_a >> 63) != (bits_b >> 63) {
        return false;
    }
    let diff = (bits_a as i64).abs_diff(bits_b as i64);
    diff == 1
}

/// Statistics collected during replay comparison.
#[derive(Debug, Default, Clone)]
pub struct CompareStats {
    pub logs_total: u64,
    pub logs_compared: u64,
    pub applied_matches: u64,
    pub applied_mismatches: u64,
    pub skip_reason_matches: u64,
    pub skip_reason_mismatches: u64,
    pub fee_or_liquidity_events: u64,
    pub state_field_matches: HashMap<String, u64>,
    pub state_field_totals: HashMap<String, u64>,
    pub signal_exact_matches: u64,
    pub signal_mismatches: u64,
    pub mismatch_categories: HashMap<String, u64>,
}

impl CompareStats {
    pub fn record_category(&mut self, cat: MismatchCategory) {
        *self.mismatch_categories.entry(cat.as_str().to_string()).or_insert(0) += 1;
    }

    pub fn record_field_match(&mut self, field: &str, is_match: bool) {
        *self.state_field_totals.entry(field.to_string()).or_insert(0) += 1;
        if is_match {
            *self.state_field_matches.entry(field.to_string()).or_insert(0) += 1;
        }
    }
}

/// Compares PoolState between Rust and Oracle.
#[allow(clippy::too_many_arguments)]
pub fn compare_pool_state(
    rust_state: Option<&PoolState>,
    orc_val: Option<&serde_json::Value>,
    i: u64,
    block: u64,
    log_index: u64,
    stats: &mut CompareStats,
    mismatches: &mut Vec<MismatchEntry>,
    max_mismatches: usize,
) {
    match (rust_state, orc_val) {
        (None, None) => {}
        (Some(_), None) => {
            stats.record_category(MismatchCategory::STATE_PRESENCE_MISMATCH);
            if mismatches.len() < max_mismatches {
                mismatches.push(MismatchEntry {
                    i,
                    block,
                    log_index,
                    category: MismatchCategory::STATE_PRESENCE_MISMATCH.as_str().to_string(),
                    message: "Rust produced PoolState but Oracle had null".to_string(),
                    rust_side: serde_json::to_value(rust_state).unwrap_or(serde_json::Value::Null),
                    oracle_side: serde_json::Value::Null,
                });
            }
        }
        (None, Some(ov)) => {
            stats.record_category(MismatchCategory::STATE_PRESENCE_MISMATCH);
            if mismatches.len() < max_mismatches {
                mismatches.push(MismatchEntry {
                    i,
                    block,
                    log_index,
                    category: MismatchCategory::STATE_PRESENCE_MISMATCH.as_str().to_string(),
                    message: "Oracle produced PoolState but Rust had None".to_string(),
                    rust_side: serde_json::Value::Null,
                    oracle_side: ov.clone(),
                });
            }
        }
        (Some(rs), Some(ov)) => {
            let mut field_mismatches: Vec<String> = Vec::new();
            let mut ulp_price_mismatch = false;

            // 1. pool
            let pool_match = rs.pool.to_hex() == ov.get("pool").and_then(|v| v.as_str()).unwrap_or("");
            stats.record_field_match("pool", pool_match);
            if !pool_match {
                field_mismatches.push("pool".to_string());
            }

            // 2. venue
            let venue_match = rs.venue.to_string() == ov.get("venue").and_then(|v| v.as_str()).unwrap_or("");
            stats.record_field_match("venue", venue_match);
            if !venue_match {
                field_mismatches.push("venue".to_string());
            }

            // 3. pair
            let orc_pair = ov.get("pair").and_then(|v| v.as_array());
            let pair_match = if let Some(arr) = orc_pair {
                if arr.len() == 2 {
                    let p0 = arr[0].as_str().unwrap_or("");
                    let p1 = arr[1].as_str().unwrap_or("");
                    format_address(&rs.pair.0) == p0 && format_address(&rs.pair.1) == p1
                } else {
                    false
                }
            } else {
                false
            };
            stats.record_field_match("pair", pair_match);
            if !pair_match {
                field_mismatches.push("pair".to_string());
            }

            // 4. price
            let orc_price_str = ov.get("price").and_then(|v| v.as_str()).unwrap_or("");
            let price_match = if let Ok(orc_price) = parse_hex_float(orc_price_str) {
                let rust_bits = rs.price.to_bits();
                let orc_bits = orc_price.to_bits();
                if rust_bits == orc_bits {
                    true
                } else if is_1_ulp_diff(rs.price, orc_price) {
                    ulp_price_mismatch = true;
                    false
                } else {
                    false
                }
            } else {
                false
            };
            stats.record_field_match("price", price_match);
            if !price_match {
                field_mismatches.push("price".to_string());
            }

            // 5. block_number
            let blk_match = rs.block_number == ov.get("block_number").and_then(|v| v.as_u64()).unwrap_or(0);
            stats.record_field_match("block_number", blk_match);
            if !blk_match {
                field_mismatches.push("block_number".to_string());
            }

            // 6. log_index
            let idx_match = rs.log_index == ov.get("log_index").and_then(|v| v.as_u64());
            stats.record_field_match("log_index", idx_match);
            if !idx_match {
                field_mismatches.push("log_index".to_string());
            }

            // 7. tx_hash
            let tx_match = rs.tx_hash.map(|h| format_b256(&h)) == ov.get("tx_hash").and_then(|v| v.as_str()).map(|s| s.to_string());
            stats.record_field_match("tx_hash", tx_match);
            if !tx_match {
                field_mismatches.push("tx_hash".to_string());
            }

            // 8. tx_index
            let tx_idx_match = rs.tx_index == ov.get("tx_index").and_then(|v| v.as_u64());
            stats.record_field_match("tx_index", tx_idx_match);
            if !tx_idx_match {
                field_mismatches.push("tx_index".to_string());
            }

            // 9. updated_local_monotonic_ns
            let mono_match = rs.updated_local_monotonic_ns == parse_u64_flexible(ov.get("updated_local_monotonic_ns"));
            stats.record_field_match("updated_local_monotonic_ns", mono_match);
            if !mono_match {
                field_mismatches.push("updated_local_monotonic_ns".to_string());
            }

            // 10. updated_wall_utc
            let orc_wall_str = ov.get("updated_wall_utc").and_then(|v| v.as_str()).unwrap_or("");
            let wall_match = if let Ok(orc_wall) = parse_hex_float(orc_wall_str) {
                rs.updated_wall_utc.to_bits() == orc_wall.to_bits()
            } else {
                false
            };
            stats.record_field_match("updated_wall_utc", wall_match);
            if !wall_match {
                field_mismatches.push("updated_wall_utc".to_string());
            }

            // 11. reserve0
            let r0_match = rs.reserve0.map(|r| r.to_string()) == ov.get("reserve0").and_then(|v| v.as_str()).map(|s| s.to_string());
            stats.record_field_match("reserve0", r0_match);
            if !r0_match {
                field_mismatches.push("reserve0".to_string());
            }

            // 12. reserve1
            let r1_match = rs.reserve1.map(|r| r.to_string()) == ov.get("reserve1").and_then(|v| v.as_str()).map(|s| s.to_string());
            stats.record_field_match("reserve1", r1_match);
            if !r1_match {
                field_mismatches.push("reserve1".to_string());
            }

            // 13. sqrt_price_x96
            let sqrt_match = rs.sqrt_price_x96.map(|s| s.to_string()) == ov.get("sqrt_price_x96").and_then(|v| v.as_str()).map(|s| s.to_string());
            stats.record_field_match("sqrt_price_x96", sqrt_match);
            if !sqrt_match {
                field_mismatches.push("sqrt_price_x96".to_string());
            }

            // 14. liquidity
            let liq_match = rs.liquidity.map(|l| l.to_string()) == ov.get("liquidity").and_then(|v| v.as_str()).map(|s| s.to_string());
            stats.record_field_match("liquidity", liq_match);
            if !liq_match {
                field_mismatches.push("liquidity".to_string());
            }

            // 15. tick
            let tick_match = rs.tick == ov.get("tick").and_then(|v| v.as_i64()).map(|v| v as i32);
            stats.record_field_match("tick", tick_match);
            if !tick_match {
                field_mismatches.push("tick".to_string());
            }

            // 16. logs_in_block
            let lib_match = rs.logs_in_block == ov.get("logs_in_block").and_then(|v| v.as_u64()).unwrap_or(0);
            stats.record_field_match("logs_in_block", lib_match);
            if !lib_match {
                field_mismatches.push("logs_in_block".to_string());
            }

            // 17. block_to_local_latency_ms
            let lat_match = rs.block_to_local_latency_ms.is_none() && ov.get("block_to_local_latency_ms").is_none_or(|v| v.is_null());
            stats.record_field_match("block_to_local_latency_ms", lat_match);
            if !lat_match {
                field_mismatches.push("block_to_local_latency_ms".to_string());
            }

            // 18. update_count
            let uc_match = rs.update_count == ov.get("update_count").and_then(|v| v.as_u64()).unwrap_or(0);
            stats.record_field_match("update_count", uc_match);
            if !uc_match {
                field_mismatches.push("update_count".to_string());
            }

            // 19. v4_swap_fee_zfo
            let zfo_match = rs.v4_swap_fee_zfo == ov.get("v4_swap_fee_zfo").and_then(|v| v.as_u64()).map(|v| v as u32);
            stats.record_field_match("v4_swap_fee_zfo", zfo_match);
            if !zfo_match {
                field_mismatches.push("v4_swap_fee_zfo".to_string());
            }

            // 20. v4_swap_fee_ofz
            let ofz_match = rs.v4_swap_fee_ofz == ov.get("v4_swap_fee_ofz").and_then(|v| v.as_u64()).map(|v| v as u32);
            stats.record_field_match("v4_swap_fee_ofz", ofz_match);
            if !ofz_match {
                field_mismatches.push("v4_swap_fee_ofz".to_string());
            }

            // 21. reserve_source_tx
            let r_tx_match = rs.reserve_source_tx.map(|h| format_b256(&h)) == ov.get("reserve_source_tx").and_then(|v| v.as_str()).map(|s| s.to_string());
            stats.record_field_match("reserve_source_tx", r_tx_match);
            if !r_tx_match {
                field_mismatches.push("reserve_source_tx".to_string());
            }

            // 22. reserve_source_log_index
            let r_idx_match = rs.reserve_source_log_index == ov.get("reserve_source_log_index").and_then(|v| v.as_u64());
            stats.record_field_match("reserve_source_log_index", r_idx_match);
            if !r_idx_match {
                field_mismatches.push("reserve_source_log_index".to_string());
            }

            // 23. reserve_source_block
            let r_blk_match = rs.reserve_source_block == ov.get("reserve_source_block").and_then(|v| v.as_u64());
            stats.record_field_match("reserve_source_block", r_blk_match);
            if !r_blk_match {
                field_mismatches.push("reserve_source_block".to_string());
            }

            if !field_mismatches.is_empty() {
                let cat = if ulp_price_mismatch && field_mismatches.len() == 1 {
                    MismatchCategory::ULP_PLATFORM
                } else {
                    MismatchCategory::STATE_FIELD_MISMATCH
                };
                stats.record_category(cat);
                if mismatches.len() < max_mismatches {
                    mismatches.push(MismatchEntry {
                        i,
                        block,
                        log_index,
                        category: cat.as_str().to_string(),
                        message: format!("PoolState field mismatch on: {:?}", field_mismatches),
                        rust_side: serde_json::to_value(rs).unwrap_or(serde_json::Value::Null),
                        oracle_side: ov.clone(),
                    });
                }
            }
        }
    }
}

/// Compares judge_pair signals between Rust and Oracle.
#[allow(clippy::too_many_arguments)]
pub fn compare_signals(
    rust_signals: &[MispriceSignal],
    orc_signals: &[OracleSignal],
    watchlist: &RuntimeWatchlist,
    i: u64,
    block: u64,
    log_index: u64,
    stats: &mut CompareStats,
    mismatches: &mut Vec<MismatchEntry>,
    max_mismatches: usize,
) {
    if rust_signals.len() == orc_signals.len() {
        let mut all_matched = true;
        let mut has_non_ulp_mismatch = false;
        let mut has_dynamic_fee_leg = false;

        for (rs, os) in rust_signals.iter().zip(orc_signals.iter()) {
            let cheap_match = rs.pool_cheap.to_hex() == os.pool_cheap;
            let exp_match = rs.pool_expensive.to_hex() == os.pool_expensive;
            let blk_match = rs.block_number == os.block_number;

            // Check floats
            let p_cheap_match = parse_hex_float(&os.price_cheap).map(|v| rs.price_cheap.to_bits() == v.to_bits()).unwrap_or(false);
            let p_exp_match = parse_hex_float(&os.price_expensive).map(|v| rs.price_expensive.to_bits() == v.to_bits()).unwrap_or(false);
            let gap_match = parse_hex_float(&os.gap_bps).map(|v| rs.gap_bps.to_bits() == v.to_bits()).unwrap_or(false);
            let hurdle_match = parse_hex_float(&os.hurdle_bps).map(|v| rs.hurdle_bps.to_bits() == v.to_bits()).unwrap_or(false);
            let excess_match = parse_hex_float(&os.excess_bps).map(|v| rs.excess_bps.to_bits() == v.to_bits()).unwrap_or(false);
            let fee_c_match = parse_hex_float(&os.fee_cheap_bps).map(|v| rs.fee_cheap_bps.to_bits() == v.to_bits()).unwrap_or(false);
            let fee_e_match = parse_hex_float(&os.fee_expensive_bps).map(|v| rs.fee_expensive_bps.to_bits() == v.to_bits()).unwrap_or(false);
            let vol_c_match = parse_hex_float(&os.usd_volume_cheap).map(|v| rs.usd_volume_cheap.to_bits() == v.to_bits()).unwrap_or(false);
            let vol_e_match = parse_hex_float(&os.usd_volume_expensive).map(|v| rs.usd_volume_expensive.to_bits() == v.to_bits()).unwrap_or(false);

            if is_pool_dynamic_fee(rs.pool_cheap, watchlist) || is_pool_dynamic_fee(rs.pool_expensive, watchlist) {
                has_dynamic_fee_leg = true;
            }

            if !cheap_match || !exp_match || !blk_match || !fee_c_match || !fee_e_match || !vol_c_match || !vol_e_match {
                all_matched = false;
                has_non_ulp_mismatch = true;
            } else if !p_cheap_match || !p_exp_match || !gap_match || !hurdle_match || !excess_match {
                all_matched = false;
                // Check if all float mismatches are at most 1 ULP
                let p_c_ulp = parse_hex_float(&os.price_cheap).map(|v| is_1_ulp_diff(rs.price_cheap, v)).unwrap_or(false);
                let p_e_ulp = parse_hex_float(&os.price_expensive).map(|v| is_1_ulp_diff(rs.price_expensive, v)).unwrap_or(false);
                let gap_ulp = parse_hex_float(&os.gap_bps).map(|v| is_1_ulp_diff(rs.gap_bps, v)).unwrap_or(false);
                let hurdle_ulp = parse_hex_float(&os.hurdle_bps).map(|v| is_1_ulp_diff(rs.hurdle_bps, v)).unwrap_or(false);
                let excess_ulp = parse_hex_float(&os.excess_bps).map(|v| is_1_ulp_diff(rs.excess_bps, v)).unwrap_or(false);

                if !p_c_ulp || !p_e_ulp || !gap_ulp || !hurdle_ulp || !excess_ulp {
                    has_non_ulp_mismatch = true;
                }
            }
        }

        if all_matched {
            stats.signal_exact_matches += 1;
        } else {
            stats.signal_mismatches += 1;
            let cat = if has_dynamic_fee_leg {
                MismatchCategory::DYNAMIC_FEE
            } else if !has_non_ulp_mismatch {
                MismatchCategory::ULP_PLATFORM
            } else {
                MismatchCategory::SIGNAL_FIELD_MISMATCH
            };
            stats.record_category(cat);
            if mismatches.len() < max_mismatches {
                mismatches.push(MismatchEntry {
                    i,
                    block,
                    log_index,
                    category: cat.as_str().to_string(),
                    message: "Signals field mismatch within same count".to_string(),
                    rust_side: serde_json::to_value(rust_signals).unwrap_or(serde_json::Value::Null),
                    oracle_side: serde_json::to_value(orc_signals).unwrap_or(serde_json::Value::Null),
                });
            }
        }
    } else {
        stats.signal_mismatches += 1;

        // Categorize count difference:
        // Check if any signal (in rust or in oracle) involves a pool from v3_onchain_venues
        let mut involves_dynamic_fee = false;
        for s in rust_signals {
            if is_pool_dynamic_fee(s.pool_cheap, watchlist) || is_pool_dynamic_fee(s.pool_expensive, watchlist) {
                involves_dynamic_fee = true;
                break;
            }
        }
        if !involves_dynamic_fee {
            for s in orc_signals {
                if let (Ok(p_c), Ok(p_e)) = (s.pool_cheap.parse(), s.pool_expensive.parse()) {
                    if is_pool_dynamic_fee(p_c, watchlist) || is_pool_dynamic_fee(p_e, watchlist) {
                        involves_dynamic_fee = true;
                        break;
                    }
                }
            }
        }

        let cat = if involves_dynamic_fee {
            MismatchCategory::DYNAMIC_FEE
        } else {
            MismatchCategory::SIGNAL_COUNT_MISMATCH
        };
        stats.record_category(cat);
        if mismatches.len() < max_mismatches {
            mismatches.push(MismatchEntry {
                i,
                block,
                log_index,
                category: cat.as_str().to_string(),
                message: format!(
                    "Signal count mismatch: Rust produced {} signals, Oracle recorded {}",
                    rust_signals.len(),
                    orc_signals.len()
                ),
                rust_side: serde_json::to_value(rust_signals).unwrap_or(serde_json::Value::Null),
                oracle_side: serde_json::to_value(orc_signals).unwrap_or(serde_json::Value::Null),
            });
        }
    }
}

fn is_pool_dynamic_fee(pool_id: rh_core::types::PoolId, watchlist: &RuntimeWatchlist) -> bool {
    if let Some(prop) = watchlist.pool_props.get(&pool_id) {
        if let Some(venue) = &prop.venue {
            if watchlist.v3_onchain_venues.contains(&venue.to_lowercase()) {
                return true;
            }
        }
        // V4 pools without static hook fee can have effective protocol fee
        if prop.is_v4 {
            return true;
        }
    }
    false
}
