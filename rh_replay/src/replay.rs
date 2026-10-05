use crate::compare::{
    compare_pool_state, compare_signals, is_fee_or_liquidity_topic, CompareStats,
};
use crate::config::Config;
use crate::loader::{load_watchlist, open_reader, CorpusReader, OracleReader};
use crate::report::write_reports;
use crate::types::{MismatchCategory, MismatchEntry, PoolId};
use rh_core::amm_state::PoolStateStore;
use rh_core::detect::{judge_pair, MAX_EXCESS_BPS_DEFAULT};
use rh_core::types::LogRef;

pub const V4_POOL_MANAGER_ADDRESS: [u8; 20] = [
    0x83, 0x66, 0xa3, 0x9c, 0xc6, 0x70, 0xb4, 0x00, 0x1a, 0x11, 0x21, 0xb8, 0xf6, 0xa4, 0x43,
    0xa6, 0x43, 0xe4, 0x09, 0x51,
];

pub fn run_replay(config: &Config) -> Result<CompareStats, String> {
    let watchlist = load_watchlist(&config.watchlist)?;
    let mut store = PoolStateStore::new(watchlist.pool_meta.clone());
    store.inherit_v2_swap_reserves = true;

    let corpus_file = open_reader(&config.corpus)?;
    let mut corpus_reader = CorpusReader::new(corpus_file);

    let oracle_file = open_reader(&config.oracle)?;
    let mut oracle_reader = OracleReader::new(oracle_file);

    let mut stats = CompareStats::default();
    let mut mismatches: Vec<MismatchEntry> = Vec::new();

    let mut log_idx = 0u64;

    loop {
        let raw_log_opt = corpus_reader.next_log()?;
        let orc_rec_opt = oracle_reader.next_record()?;

        match (raw_log_opt, orc_rec_opt) {
            (None, None) => break,
            (Some(_), None) => {
                return Err(format!(
                    "Corpus has more records than Oracle dump (stopped at log index {})",
                    log_idx
                ));
            }
            (None, Some(_)) => {
                return Err(format!(
                    "Oracle dump has more records than Corpus (stopped at log index {})",
                    log_idx
                ));
            }
            (Some(raw_log), Some(orc)) => {
                stats.logs_total += 1;
                let decoded_log = match raw_log.decode() {
                    Ok(d) => d,
                    Err(e) => {
                        return Err(format!("Failed to decode log at index {}: {}", log_idx, e));
                    }
                };

                let blk = decoded_log.block;
                let idx = decoded_log.log_index;
                let synth_mono_ns = blk * 1_000_000_000 + idx * 1_000;
                let synth_wall_utc = 1700000000.0 + (blk as f64) + (idx as f64) * 0.001;

                let is_fee_or_liq = decoded_log
                    .topics
                    .first()
                    .is_some_and(is_fee_or_liquidity_topic);

                if is_fee_or_liq {
                    stats.fee_or_liquidity_events += 1;
                    let rust_applied = true;
                    if rust_applied == orc.applied {
                        stats.applied_matches += 1;
                    } else {
                        stats.applied_mismatches += 1;
                        stats.record_category(MismatchCategory::APPLIED_MISMATCH);
                    }

                    // Pool key for state lookup (if any previous state exists)
                    let pool_id = if decoded_log.address == V4_POOL_MANAGER_ADDRESS
                        && decoded_log.topics.len() > 1
                    {
                        PoolId::V4(decoded_log.topics[1])
                    } else {
                        PoolId::Address(decoded_log.address)
                    };

                    let prev_state = store.states.get(&pool_id);
                    compare_pool_state(
                        prev_state,
                        orc.pool_state_after.as_ref(),
                        orc.i,
                        blk,
                        idx,
                        &mut stats,
                        &mut mismatches,
                        config.max_mismatches,
                    );

                    compare_signals(
                        &[],
                        &orc.signals,
                        &watchlist,
                        orc.i,
                        blk,
                        idx,
                        &mut stats,
                        &mut mismatches,
                        config.max_mismatches,
                    );
                } else {
                    let log_ref = LogRef {
                        address: decoded_log.address,
                        topics: decoded_log.topics.clone(),
                        data: &decoded_log.data,
                        block: blk,
                        log_index: idx,
                        tx_index: decoded_log.tx_index,
                        removed: decoded_log.removed,
                        tx_hash: decoded_log.tx_hash,
                    };

                    let stale_before = store.skipped_stale_out_of_order;
                    let (rust_applied, updated_pool) = {
                        let updated = store.update_from_log_with_wall(
                            &log_ref,
                            synth_mono_ns,
                            synth_wall_utc,
                        );
                        (updated.is_some(), updated.map(|s| s.pool))
                    };

                    if rust_applied == orc.applied {
                        stats.applied_matches += 1;
                    } else {
                        stats.applied_mismatches += 1;
                        stats.record_category(MismatchCategory::APPLIED_MISMATCH);
                        if mismatches.len() < config.max_mismatches {
                            mismatches.push(MismatchEntry {
                                i: orc.i,
                                block: blk,
                                log_index: idx,
                                category: MismatchCategory::APPLIED_MISMATCH.as_str().to_string(),
                                message: format!(
                                    "applied mismatch: rust={}, oracle={}",
                                    rust_applied, orc.applied
                                ),
                                rust_side: serde_json::json!({ "applied": rust_applied }),
                                oracle_side: serde_json::json!({ "applied": orc.applied }),
                            });
                        }
                    }

                    if !rust_applied {
                        let rust_skip_reason = if store.skipped_stale_out_of_order > stale_before {
                            "stale_out_of_order"
                        } else {
                            let pool_id = if decoded_log.address == V4_POOL_MANAGER_ADDRESS
                                && decoded_log.topics.len() > 1
                            {
                                PoolId::V4(decoded_log.topics[1])
                            } else {
                                PoolId::Address(decoded_log.address)
                            };

                            if watchlist.pool_meta.contains_key(&pool_id) {
                                "undecodable"
                            } else {
                                "unknown_pool"
                            }
                        };

                        if let Some(orc_sr) = &orc.skip_reason {
                            if orc_sr == rust_skip_reason {
                                stats.skip_reason_matches += 1;
                            } else {
                                stats.skip_reason_mismatches += 1;
                                stats.record_category(MismatchCategory::SKIP_REASON_MISMATCH);
                            }
                        }

                        // PoolState and signals should both be empty
                        let pool_id = if decoded_log.address == V4_POOL_MANAGER_ADDRESS
                            && decoded_log.topics.len() > 1
                        {
                            PoolId::V4(decoded_log.topics[1])
                        } else {
                            PoolId::Address(decoded_log.address)
                        };
                        let cur_state = store.states.get(&pool_id);
                        compare_pool_state(
                            cur_state,
                            orc.pool_state_after.as_ref(),
                            orc.i,
                            blk,
                            idx,
                            &mut stats,
                            &mut mismatches,
                            config.max_mismatches,
                        );

                        compare_signals(
                            &[],
                            &orc.signals,
                            &watchlist,
                            orc.i,
                            blk,
                            idx,
                            &mut stats,
                            &mut mismatches,
                            config.max_mismatches,
                        );
                    } else {
                        let pool_id = updated_pool.expect("pool must exist when applied");
                        let updated_state = store.states.get(&pool_id).expect("state must exist");

                        // Compare updated state
                        compare_pool_state(
                            Some(updated_state),
                            orc.pool_state_after.as_ref(),
                            orc.i,
                            blk,
                            idx,
                            &mut stats,
                            &mut mismatches,
                            config.max_mismatches,
                        );

                        // Generate judge_pair signals
                        let mut rust_signals = Vec::new();
                        if let Some(other_pools) = watchlist.pair_to_pools.get(&updated_state.pair) {
                            for other_id in other_pools {
                                if other_id == &updated_state.pool {
                                    continue;
                                }
                                let other_state = match store.states.get(other_id) {
                                    Some(s) => s,
                                    None => continue,
                                };

                                let fee_a = watchlist
                                    .pool_props
                                    .get(&updated_state.pool)
                                    .map(|p| p.fee_bps)
                                    .unwrap_or(0.0);
                                let fee_b = watchlist
                                    .pool_props
                                    .get(other_id)
                                    .map(|p| p.fee_bps)
                                    .unwrap_or(0.0);
                                let vol_a = watchlist
                                    .pool_props
                                    .get(&updated_state.pool)
                                    .map(|p| p.usd_volume.unwrap_or(0.0))
                                    .unwrap_or(0.0);
                                let vol_b = watchlist
                                    .pool_props
                                    .get(other_id)
                                    .map(|p| p.usd_volume.unwrap_or(0.0))
                                    .unwrap_or(0.0);

                                if let Some(sig) = judge_pair(
                                    updated_state,
                                    other_state,
                                    fee_a,
                                    fee_b,
                                    vol_a,
                                    vol_b,
                                    MAX_EXCESS_BPS_DEFAULT,
                                    config.min_pool_usd_volume,
                                ) {
                                    rust_signals.push(sig);
                                }
                            }
                        }

                        // Compare signals
                        compare_signals(
                            &rust_signals,
                            &orc.signals,
                            &watchlist,
                            orc.i,
                            blk,
                            idx,
                            &mut stats,
                            &mut mismatches,
                            config.max_mismatches,
                        );
                    }
                }

                stats.logs_compared += 1;
                log_idx += 1;
            }
        }
    }

    write_reports(&config.out, &stats, &mismatches)?;
    Ok(stats)
}
