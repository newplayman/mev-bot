use crate::types::{
    format_address, format_b256, parse_u64_flexible, MismatchCategory, MismatchEntry, OracleSignal,
};
use rh_core::amm_state::PoolState;
use rh_core::detect::MispriceSignal;
use rh_core::types::parse_hex_float;
use serde::Serialize;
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
    pub signals_detected: u64,
    pub signals_skipped_onchain_fee_untrusted: u64,
    pub signals_skipped_fee_unresolved: u64,
    pub v4_effective_fee_swap_log_applied: u64,
    pub confusion_matrix: std::collections::BTreeMap<String, std::collections::BTreeMap<String, u64>>,
    pub estimate_field_matches: HashMap<String, u64>,
    pub estimate_field_totals: HashMap<String, u64>,
    pub order_field_matches: HashMap<String, u64>,
    pub order_field_totals: HashMap<String, u64>,
    pub tape_miss_count: u64,
    pub total_signals_evaluated: u64,
    pub oracle_signals_total: u64,
    pub rust_signals_total: u64,
    pub rust_only_signals: u64,
    pub gate_outcome_matches: u64,
    pub gate_outcome_mismatches: u64,
    pub order_exact_matches: u64,
    pub order_mismatches: u64,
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

    pub fn record_confusion(&mut self, oracle_outcome: &str, rust_outcome: &str) {
        let row = self.confusion_matrix.entry(oracle_outcome.to_string()).or_default();
        *row.entry(rust_outcome.to_string()).or_insert(0) += 1;
        self.total_signals_evaluated += 1;
        if oracle_outcome == rust_outcome {
            self.gate_outcome_matches += 1;
        } else {
            self.gate_outcome_mismatches += 1;
        }
    }

    pub fn record_estimate_field(&mut self, field: &str, is_match: bool) {
        *self.estimate_field_totals.entry(field.to_string()).or_insert(0) += 1;
        if is_match {
            *self.estimate_field_matches.entry(field.to_string()).or_insert(0) += 1;
        }
    }

    pub fn record_order_field(&mut self, field: &str, is_match: bool) {
        *self.order_field_totals.entry(field.to_string()).or_insert(0) += 1;
        if is_match {
            *self.order_field_matches.entry(field.to_string()).or_insert(0) += 1;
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
                rs.price.to_bits() == orc_price.to_bits()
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
                stats.record_category(MismatchCategory::STATE_FIELD_MISMATCH);
                if mismatches.len() < max_mismatches {
                    mismatches.push(MismatchEntry {
                        i,
                        block,
                        log_index,
                        category: MismatchCategory::STATE_FIELD_MISMATCH.as_str().to_string(),
                        message: format!("PoolState field mismatch on: {:?}", field_mismatches),
                        rust_side: serde_json::to_value(rs).unwrap_or(serde_json::Value::Null),
                        oracle_side: ov.clone(),
                    });
                }
            }
        }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct ReplaySignal {
    pub signal: MispriceSignal,
    pub gate_outcome: String,
    pub estimate: Option<serde_json::Value>,
    pub order: Option<serde_json::Value>,
    /// In-memory identity for the B′ winner opportunity. It is deliberately excluded
    /// from replay/diagnostic JSON and is consumed only after OrderPath returns Sent.
    #[serde(skip)]
    pub local2_dedup_ticket: Option<Local2DedupTicket>,
    /// Test-mock observation of the exact estimate-entry Gate snapshot.
    #[cfg(all(feature = "test-mock", debug_assertions))]
    #[serde(skip)]
    pub local2_gate_in_flight_at_estimate: Option<bool>,
    #[serde(skip)]
    pub gate_decision_ns: Option<u64>,
    #[serde(skip)]
    pub order_built_ns: Option<u64>,
    /// Per-phase nanosecond timestamps (mono_ns at the point each phase completes).
    /// All optional: only populated in shadow/live mode.
    #[serde(skip)]
    pub t_after_judge_gates: Option<u64>,
    #[serde(skip)]
    pub t_after_window_lookup: Option<u64>,
    #[serde(skip)]
    pub t_after_prescreen: Option<u64>,
    #[serde(skip)]
    pub t_after_post_gates: Option<u64>,
    #[serde(skip)]
    pub frame_id: Option<u64>,
    #[serde(skip)]
    pub last_relevant_log_arrival_ns: Option<u64>,
    #[serde(skip)]
    pub eval_start_ns: Option<u64>,
    #[serde(skip)]
    pub eval_end_ns: Option<u64>,
    #[serde(skip)]
    pub epoch: Option<u64>,
    #[serde(skip)]
    pub block_hash: Option<[u8; 32]>,
}

impl ReplaySignal {
    pub fn new(
        signal: MispriceSignal,
        gate_outcome: String,
        estimate: Option<serde_json::Value>,
        order: Option<serde_json::Value>,
    ) -> Self {
        let now = rh_hotpath::clock::mono_ns();
        let order_built_ns = if order.is_some() { Some(now) } else { None };
        Self {
            signal,
            gate_outcome,
            estimate,
            order,
            local2_dedup_ticket: None,
            #[cfg(all(feature = "test-mock", debug_assertions))]
            local2_gate_in_flight_at_estimate: None,
            gate_decision_ns: Some(now),
            order_built_ns,
            t_after_judge_gates: None,
            t_after_window_lookup: None,
            t_after_prescreen: None,
            t_after_post_gates: None,
            frame_id: None,
            last_relevant_log_arrival_ns: None,
            eval_start_ns: None,
            eval_end_ns: None,
            epoch: None,
            block_hash: None,
        }
    }
}

/// Exact local2 dedup identity carried from the estimate that built an order.
/// This is process-local metadata, never part of any external schema.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Local2DedupTicket {
    pub dk: (String, String, u64),
    pub fingerprint: String,
    pub block: u64,
}

pub fn compare_estimate(
    rust_est: Option<&serde_json::Value>,
    orc_est: Option<&serde_json::Value>,
    stats: &mut CompareStats,
    diffs: &mut Vec<String>,
) {
    match (rust_est, orc_est) {
        (None, None) => {}
        (Some(_), None) => {
            diffs.push("Rust produced estimate but Oracle had None".to_string());
        }
        (None, Some(_)) => {
            diffs.push("Oracle produced estimate but Rust had None".to_string());
        }
        (Some(re), Some(oe)) => {
            if let (Some(rm), Some(om)) = (re.as_object(), oe.as_object()) {
                for (k, ov) in om {
                    let rv = rm.get(k);
                    let is_match = match (rv, ov) {
                        (Some(serde_json::Value::String(rs)), serde_json::Value::String(os)) => {
                            if k.ends_with("_usd") || k == "effective_excess" {
                                if let (Ok(rf), Ok(of)) = (parse_hex_float(rs), parse_hex_float(os)) {
                                    rf.to_bits() == of.to_bits()
                                } else {
                                    rs == os
                                }
                            } else {
                                rs == os
                            }
                        }
                        (Some(r_val), o_val) => r_val == o_val,
                        (None, _) => false,
                    };
                    stats.record_estimate_field(k, is_match);
                    if !is_match {
                        diffs.push(format!("estimate.{} mismatch: rust={:?} vs oracle={:?}", k, rv, ov));
                    }
                }
            }
        }
    }
}

pub fn compare_order(
    rust_order: Option<&serde_json::Value>,
    orc_order: Option<&serde_json::Value>,
    stats: &mut CompareStats,
    diffs: &mut Vec<String>,
) {
    match (rust_order, orc_order) {
        (None, None) => {}
        (Some(_), None) => {
            diffs.push("Rust produced order but Oracle had None".to_string());
            stats.order_mismatches += 1;
        }
        (None, Some(_)) => {
            diffs.push("Oracle produced order but Rust had None".to_string());
            stats.order_mismatches += 1;
        }
        (Some(ro), Some(oo)) => {
            let mut all_order_fields_matched = true;
            if let (Some(rm), Some(om)) = (ro.as_object(), oo.as_object()) {
                for (k, ov) in om {
                    let rv = rm.get(k);
                    let is_match = match (rv, ov) {
                        (Some(serde_json::Value::String(rs)), serde_json::Value::String(os)) => {
                            if k.ends_with("_usd") || k == "excess_bps" || k == "gap_bps" || k == "hurdle_bps" || k == "submit_latency_ms_assumed" || k == "eth_price_usd_used" || k.starts_with("tax_deficit_bps") {
                                if let (Ok(rf), Ok(of)) = (parse_hex_float(rs), parse_hex_float(os)) {
                                    rf.to_bits() == of.to_bits()
                                } else {
                                    rs == os
                                }
                            } else {
                                rs == os
                            }
                        }
                        (Some(serde_json::Value::Object(ro_sub)), serde_json::Value::Object(oo_sub)) => {
                            let mut sub_match = true;
                            for (sub_k, sub_ov) in oo_sub {
                                if let Some(sub_rv) = ro_sub.get(sub_k) {
                                    if sub_k.ends_with("_utc") || sub_k == "price" {
                                        if let (Some(s_rs), Some(s_os)) = (sub_rv.as_str(), sub_ov.as_str()) {
                                            if let (Ok(rf), Ok(of)) = (parse_hex_float(s_rs), parse_hex_float(s_os)) {
                                                if rf.to_bits() != of.to_bits() { sub_match = false; }
                                            } else if s_rs != s_os { sub_match = false; }
                                        } else if sub_rv != sub_ov { sub_match = false; }
                                    } else if sub_rv != sub_ov {
                                        sub_match = false;
                                    }
                                } else {
                                    sub_match = false;
                                }
                            }
                            sub_match
                        }
                        (Some(r_val), o_val) => r_val == o_val,
                        (None, _) => false,
                    };
                    stats.record_order_field(k, is_match);
                    if !is_match {
                        all_order_fields_matched = false;
                        diffs.push(format!("order.{} mismatch: rust={:?} vs oracle={:?}", k, rv, ov));
                    }
                }
            }
            if all_order_fields_matched {
                stats.order_exact_matches += 1;
            } else {
                stats.order_mismatches += 1;
            }
        }
    }
}

/// Placeholder outcome used in the confusion matrix when one side has a signal the other lacks.
pub const NO_RUST_SIGNAL: &str = "<NO_RUST_SIGNAL>";
pub const NO_ORACLE_SIGNAL: &str = "<NO_ORACLE_SIGNAL>";

/// Compares judge_pair signals between Rust and Oracle.
///
/// Signals are aligned by key `(pool_cheap, pool_expensive, block_number)` in order of appearance.
/// EVERY oracle signal is counted exactly once in the gate-outcome confusion matrix:
/// - aligned: (oracle outcome, rust outcome);
/// - oracle signal with no Rust counterpart: (oracle outcome, NO_RUST_SIGNAL);
/// - Rust signal with no oracle counterpart: (NO_ORACLE_SIGNAL, rust outcome).
///
/// Rows whose signal counts differ are therefore never silently skipped.
#[allow(clippy::too_many_arguments)]
pub fn compare_signals(
    rust_signals: &[ReplaySignal],
    orc_signals: &[OracleSignal],
    i: u64,
    block: u64,
    log_index: u64,
    stats: &mut CompareStats,
    mismatches: &mut Vec<MismatchEntry>,
    max_mismatches: usize,
) {
    stats.oracle_signals_total += orc_signals.len() as u64;
    stats.rust_signals_total += rust_signals.len() as u64;

    let mut rust_used = vec![false; rust_signals.len()];
    let mut all_matched = true;
    let mut diff_reasons: Vec<String> = Vec::new();

    for (idx, os) in orc_signals.iter().enumerate() {
        let found = rust_signals.iter().enumerate().position(|(ri, rs)| {
            !rust_used[ri]
                && rs.signal.pool_cheap.to_hex() == os.pool_cheap
                && rs.signal.pool_expensive.to_hex() == os.pool_expensive
                && rs.signal.block_number == os.block_number
        });
        let ri = match found {
            Some(ri) => ri,
            None => {
                all_matched = false;
                diff_reasons.push(format!("oracle signal[{idx}] has no Rust counterpart"));
                if let Some(o_outcome) = os.gate_outcome.as_deref() {
                    stats.record_confusion(o_outcome, NO_RUST_SIGNAL);
                    stats.record_category(MismatchCategory::GATE_OUTCOME_MISMATCH);
                }
                let mut sink = Vec::new();
                compare_order(None, os.order.as_ref(), stats, &mut sink);
                continue;
            }
        };
        rust_used[ri] = true;
        let rs = &rust_signals[ri];
        let sig = &rs.signal;
        let cheap_match = sig.pool_cheap.to_hex() == os.pool_cheap;
        let exp_match = sig.pool_expensive.to_hex() == os.pool_expensive;
        let blk_match = sig.block_number == os.block_number;

        // Bit-exact float comparisons
        let p_cheap_match = parse_hex_float(&os.price_cheap).map(|v| sig.price_cheap.to_bits() == v.to_bits()).unwrap_or(false);
        let p_exp_match = parse_hex_float(&os.price_expensive).map(|v| sig.price_expensive.to_bits() == v.to_bits()).unwrap_or(false);
        let gap_match = parse_hex_float(&os.gap_bps).map(|v| sig.gap_bps.to_bits() == v.to_bits()).unwrap_or(false);
        let hurdle_match = parse_hex_float(&os.hurdle_bps).map(|v| sig.hurdle_bps.to_bits() == v.to_bits()).unwrap_or(false);
        let excess_match = parse_hex_float(&os.excess_bps).map(|v| sig.excess_bps.to_bits() == v.to_bits()).unwrap_or(false);
        let fee_c_match = parse_hex_float(&os.fee_cheap_bps).map(|v| sig.fee_cheap_bps.to_bits() == v.to_bits()).unwrap_or(false);
        let fee_e_match = parse_hex_float(&os.fee_expensive_bps).map(|v| sig.fee_expensive_bps.to_bits() == v.to_bits()).unwrap_or(false);
        let vol_c_match = parse_hex_float(&os.usd_volume_cheap).map(|v| sig.usd_volume_cheap.to_bits() == v.to_bits()).unwrap_or(false);
        let vol_e_match = parse_hex_float(&os.usd_volume_expensive).map(|v| sig.usd_volume_expensive.to_bits() == v.to_bits()).unwrap_or(false);

        if !cheap_match || !exp_match || !blk_match || !fee_c_match || !fee_e_match || !vol_c_match || !vol_e_match || !p_cheap_match || !p_exp_match || !gap_match || !hurdle_match || !excess_match {
            all_matched = false;
            diff_reasons.push(format!("signal[{idx}] field diff"));
        }

        // Gate outcome confusion matrix recording & check (if oracle provided it)
        if let Some(o_outcome) = os.gate_outcome.as_deref() {
            let r_outcome = &rs.gate_outcome;
            stats.record_confusion(o_outcome, r_outcome);
            if o_outcome != r_outcome {
                all_matched = false;
                diff_reasons.push(format!("signal[{idx}] outcome diff: rust={r_outcome} vs oracle={o_outcome}"));
                stats.record_category(MismatchCategory::GATE_OUTCOME_MISMATCH);
            }
        }

        // Estimate field comparison
        compare_estimate(rs.estimate.as_ref(), os.estimate.as_ref(), stats, &mut diff_reasons);

        // Order field comparison
        compare_order(rs.order.as_ref(), os.order.as_ref(), stats, &mut diff_reasons);
    }

    for (ri, rs) in rust_signals.iter().enumerate() {
        if rust_used[ri] {
            continue;
        }
        all_matched = false;
        diff_reasons.push(format!("rust signal[{ri}] has no oracle counterpart"));
        stats.rust_only_signals += 1;
        stats.record_confusion(NO_ORACLE_SIGNAL, &rs.gate_outcome);
        stats.record_category(MismatchCategory::GATE_OUTCOME_MISMATCH);
        let mut sink = Vec::new();
        compare_order(rs.order.as_ref(), None, stats, &mut sink);
    }

    if rust_signals.len() != orc_signals.len() {
        stats.signal_mismatches += 1;
        stats.record_category(MismatchCategory::SIGNAL_COUNT_MISMATCH);
        if mismatches.len() < max_mismatches {
            mismatches.push(MismatchEntry {
                i,
                block,
                log_index,
                category: MismatchCategory::SIGNAL_COUNT_MISMATCH.as_str().to_string(),
                message: format!(
                    "Signal count mismatch: Rust produced {} signals, Oracle recorded {}: {:?}",
                    rust_signals.len(),
                    orc_signals.len(),
                    diff_reasons
                ),
                rust_side: serde_json::to_value(rust_signals).unwrap_or(serde_json::Value::Null),
                oracle_side: serde_json::to_value(orc_signals).unwrap_or(serde_json::Value::Null),
            });
        }
    } else if all_matched && diff_reasons.is_empty() {
        stats.signal_exact_matches += 1;
    } else {
        stats.signal_mismatches += 1;
        stats.record_category(MismatchCategory::SIGNAL_FIELD_MISMATCH);
        if mismatches.len() < max_mismatches {
            mismatches.push(MismatchEntry {
                i,
                block,
                log_index,
                category: MismatchCategory::SIGNAL_FIELD_MISMATCH.as_str().to_string(),
                message: format!("Signals diff within same count: {:?}", diff_reasons),
                rust_side: serde_json::to_value(rust_signals).unwrap_or(serde_json::Value::Null),
                oracle_side: serde_json::to_value(orc_signals).unwrap_or(serde_json::Value::Null),
            });
        }
    }
}
