use crate::compare::{
    compare_pool_state, compare_signals, is_fee_or_liquidity_topic, CompareStats,
};
use crate::config::Config;
use crate::loader::{load_watchlist, open_reader, CorpusReader, OracleReader};
use crate::report::write_reports;
use crate::types::{MismatchCategory, MismatchEntry, PoolId, RuntimeWatchlist};
use rh_core::amm_state::{PoolState, PoolStateStore};
use rh_core::detect::{judge_pair, MispriceSignal, MAX_EXCESS_BPS_DEFAULT};
use rh_core::types::LogRef;

pub const V4_POOL_MANAGER_ADDRESS: [u8; 20] = [
    0x83, 0x66, 0xa3, 0x9c, 0xc6, 0x70, 0xb4, 0x00, 0x1a, 0x11, 0x21, 0xb8, 0xf6, 0xa4, 0x43,
    0xa6, 0x43, 0xe4, 0x09, 0x51,
];

/// Pre-judge gates mirroring Python SignalPipeline._try_signal (tools/shadow/pipeline.py ~L4335-L4505)
fn try_signal(
    state_a: &PoolState,
    state_b: &PoolState,
    watchlist: &RuntimeWatchlist,
    stats: &mut CompareStats,
    min_pool_usd_volume: f64,
) -> Option<MispriceSignal> {
    let prop_a = watchlist.pool_props.get(&state_a.pool)?;
    let prop_b = watchlist.pool_props.get(&state_b.pool)?;

    // 1. Fee resolution ok check (pipeline.py L4353-L4355)
    if !prop_a.fee_ok || !prop_b.fee_ok {
        stats.signals_skipped_fee_unresolved += 1;
        return None;
    }

    let mut fee_a_bps = prop_a.fee_bps;
    let mut fee_b_bps = prop_b.fee_bps;

    // 2. V3 onchain fee venues check (pipeline.py L4360-L4389)
    // In offline replay, windows are not bootstrapped (win is None),
    // so any pool in v3_onchain_fee_venues is untrusted.
    if !watchlist.v3_onchain_venues.is_empty() {
        let a_is_v3_onchain = prop_a.is_v3
            && prop_a
                .venue
                .as_ref()
                .is_some_and(|v| watchlist.v3_onchain_venues.contains(&v.to_lowercase()));
        let b_is_v3_onchain = prop_b.is_v3
            && prop_b
                .venue
                .as_ref()
                .is_some_and(|v| watchlist.v3_onchain_venues.contains(&v.to_lowercase()));

        if a_is_v3_onchain || b_is_v3_onchain {
            stats.signals_skipped_onchain_fee_untrusted += 1;
            return None;
        }
    }

    // 3. V4 effective fee override (pipeline.py L4475-L4486 / local_quote.py L154-L177)
    // Priority:
    // 1. last Swap-log fee seen for this direction: PoolState.v4_swap_fee_zfo
    // 2. slot0 (none offline)
    // 3. registry fee (already prop.fee_bps)
    if prop_a.is_v4 {
        if let Some(logged) = state_a.v4_swap_fee_zfo {
            if logged < 1_000_000 {
                fee_a_bps = logged as f64 / 100.0;
                stats.v4_effective_fee_swap_log_applied += 1;
            }
        }
    }
    if prop_b.is_v4 {
        if let Some(logged) = state_b.v4_swap_fee_zfo {
            if logged < 1_000_000 {
                fee_b_bps = logged as f64 / 100.0;
                stats.v4_effective_fee_swap_log_applied += 1;
            }
        }
    }

    let vol_a = prop_a.usd_volume.unwrap_or(0.0);
    let vol_b = prop_b.usd_volume.unwrap_or(0.0);

    let sig = judge_pair(
        state_a,
        state_b,
        fee_a_bps,
        fee_b_bps,
        vol_a,
        vol_b,
        MAX_EXCESS_BPS_DEFAULT,
        min_pool_usd_volume,
    );

    if sig.is_some() {
        stats.signals_detected += 1;
    }

    sig
}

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

                        // Generate judge_pair signals through pre-judge gates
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

                                if let Some(sig) = try_signal(
                                    updated_state,
                                    other_state,
                                    &watchlist,
                                    &mut stats,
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
