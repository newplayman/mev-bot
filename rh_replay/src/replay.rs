use crate::compare::{compare_pool_state, compare_signals, CompareStats};
use crate::config::{Config, QuoteMode};
use crate::loader::{
    load_watchlist, open_reader, parse_rfc3339_utc_epoch, peek_corpus_first_block,
    peek_corpus_first_recv, read_corpus_meta, CorpusReader,
    OracleReader,
};
use crate::pipeline::{LogOutcome, Pipeline};
use crate::report::write_reports;
use crate::rpc::{RpcClient, TapeRpc};
use std::io::BufRead;
use crate::types::{
    encode_execute_arb, encode_execute_arb_mixed, format_address, format_hex_float,
    leg_bytes_for_pool, serialize_pool_state, MarketRefs, MismatchCategory, MismatchEntry,
    PairPersistenceTable, PoolId, PoolMeta, RuntimeWatchlist, ShadowOrder, TaxCache, USDC_ADDRESS,
    USDG_ADDRESS,
};
use crate::window::{canonical_pool_key, LocalStateStore};
use rh_core::amm_state::PoolState;
use rh_core::detect::MispriceSignal;
use rh_core::V2FeeTable;
use ruint::aliases::U256;
use sha2::{Digest, Sha256};

pub const V4_POOL_MANAGER_ADDRESS: [u8; 20] = [
    0x83, 0x66, 0xa3, 0x9c, 0xc6, 0x70, 0xb4, 0x00, 0x1a, 0x11, 0x21, 0xb8, 0xf6, 0xa4, 0x43,
    0xa6, 0x43, 0xe4, 0x09, 0x51,
];

#[derive(Debug, Default)]
pub struct DeterministicClock {
    pub ns: std::sync::atomic::AtomicU64,
}

impl rh_quote::types::Clock for DeterministicClock {
    fn perf_counter_ns(&self) -> u64 {
        self.ns.load(std::sync::atomic::Ordering::Relaxed)
    }

    fn monotonic_ns(&self) -> u64 {
        self.ns.load(std::sync::atomic::Ordering::Relaxed)
    }
}

pub fn to_quote_meta(pid: PoolId, meta: &PoolMeta) -> rh_quote::types::PoolQuoteMeta {
    rh_quote::types::PoolQuoteMeta {
        pool: pid,
        token0: meta.token0,
        token1: meta.token1,
        fee: meta.fee,
        is_v2: !meta.is_v3 && !meta.is_v4,
        is_v3: meta.is_v3,
        is_v4: meta.is_v4,
        tick_spacing: meta.tick_spacing,
        hooks: meta.hooks,
        factory: meta.factory,
        usd_volume: meta.usd_volume,
        hook_tier: None,
        hook_model: None,
    }
}

/// Extra inputs of the order builder that come from the pipeline's own state.
#[derive(Clone, Copy, Debug)]
pub struct OrderBuildInputs {
    pub state_block_cheap: u64,
    pub state_block_expensive: u64,
    /// Python `rec_extra["fee_bps_cheap"]`: `int(fee_res.fee_bps)` or `int(onchain_fee_pips / 100.0)`.
    pub fee_bps_cheap_int: u32,
    pub fee_bps_expensive_int: u32,
    /// `signal.warmup`: market refs unknown when the signal was detected.
    pub warmup: bool,
}

fn resolve_initial_fee_source(meta: &PoolMeta, v2_fee_table: &V2FeeTable) -> String {
    if meta.is_v4 || meta.is_v3 {
        "pool_registry.json.fee (on-chain fee tier, pips)".to_string()
    } else {
        let res = rh_core::resolve_v2_fee(meta, Some(v2_fee_table));
        if res.ok {
            res.source
        } else {
            res.reason
        }
    }
}

thread_local! {
    /// Test/diagnostic hook: number of `build_shadow_order` calls made on this thread.
    /// Thread-local so parallel tests do not see each other's calls; one `Cell` increment
    /// per built order (negligible next to the order build itself).
    static BUILD_SHADOW_ORDER_CALLS: std::cell::Cell<u64> = const { std::cell::Cell::new(0) };
}

/// Number of `build_shadow_order` calls made so far on the current thread (monotonic).
pub fn build_shadow_order_calls() -> u64 {
    BUILD_SHADOW_ORDER_CALLS.with(|c| c.get())
}

#[allow(clippy::too_many_arguments)]
pub fn build_shadow_order(
    sig: &MispriceSignal,
    meta_c: &PoolMeta,
    meta_e: &PoolMeta,
    res: &rh_quote::types::LocalPrescreenResult,
    quote: &rh_quote::types::QuoteResult,
    market_refs: &MarketRefs,
    tax_status: &rh_quote::types::CachedTaxStatus,
    synth_wall_utc: f64,
    _blk: u64,
    idx: u64,
    hurdle_bps: f64,
    excess_bps: f64,
    local_state_store: &LocalStateStore,
    st_c: &PoolState,
    st_e: &PoolState,
    watchlist: &RuntimeWatchlist,
    v2_fee_table: &V2FeeTable,
    inputs: OrderBuildInputs,
) -> ShadowOrder {
    BUILD_SHADOW_ORDER_CALLS.with(|c| c.set(c.get() + 1));
    let cheap_key = canonical_pool_key(&sig.pool_cheap.to_hex());
    let exp_key = canonical_pool_key(&sig.pool_expensive.to_hex());

    let win_c = local_state_store.windows.get(&cheap_key);
    let win_e = local_state_store.windows.get(&exp_key);

    let is_v3_onchain_cheap = meta_c.is_v3
        && watchlist
            .pool_props
            .get(&sig.pool_cheap)
            .and_then(|prop| prop.venue.as_ref())
            .is_some_and(|v| watchlist.v3_onchain_venues.contains(&v.to_lowercase()));
    let fee_source_cheap = if is_v3_onchain_cheap && win_c.is_some_and(|w| w.window.onchain_fee_pips.is_some()) {
        win_c.map(|w| w.window.fee_source.clone()).unwrap_or_else(|| "onchain_fee()".to_string())
    } else {
        resolve_initial_fee_source(meta_c, v2_fee_table)
    };

    let is_v3_onchain_expensive = meta_e.is_v3
        && watchlist
            .pool_props
            .get(&sig.pool_expensive)
            .and_then(|prop| prop.venue.as_ref())
            .is_some_and(|v| watchlist.v3_onchain_venues.contains(&v.to_lowercase()));
    let fee_source_expensive = if is_v3_onchain_expensive && win_e.is_some_and(|w| w.window.onchain_fee_pips.is_some()) {
        win_e.map(|w| w.window.fee_source.clone()).unwrap_or_else(|| "onchain_fee()".to_string())
    } else {
        resolve_initial_fee_source(meta_e, v2_fee_table)
    };

    // Python `fee_res.fee_status`: registry-verified fee unless the export says otherwise.
    let fee_status_of = |pid: &PoolId| -> String {
        watchlist
            .pool_props
            .get(pid)
            .and_then(|p| p.fee_status.clone())
            .unwrap_or_else(|| "VERIFIED".to_string())
    };
    let fee_status_cheap = fee_status_of(&sig.pool_cheap);
    let fee_status_expensive = fee_status_of(&sig.pool_expensive);

    let venue_cheap = if meta_c.is_v4 {
        "v4"
    } else if meta_c.is_v3 {
        "v3"
    } else {
        "v2"
    }
    .to_string();
    let venue_expensive = if meta_e.is_v4 {
        "v4"
    } else if meta_e.is_v3 {
        "v3"
    } else {
        "v2"
    }
    .to_string();

    let fee_bps_cheap_int = inputs.fee_bps_cheap_int;
    let fee_bps_expensive_int = inputs.fee_bps_expensive_int;

    let leg_a_bytes = leg_bytes_for_pool(&sig.pool_cheap, meta_c, fee_bps_cheap_int);
    let leg_b_bytes = leg_bytes_for_pool(&sig.pool_expensive, meta_e, fee_bps_expensive_int);

    let exec_sim_calldata = encode_execute_arb_mixed(
        &leg_a_bytes,
        &leg_b_bytes,
        &quote.tok_quote,
        &quote.tok_base,
        quote.direction,
        quote.size_quote_units,
    );

    let gross_profit_usd = res.best_gross_usd.unwrap_or(0.0);
    let gross_profit_units = quote.gross_profit_quote_units.to_f64();
    let raw_to_usd_ratio = if gross_profit_units > 0.0 {
        gross_profit_usd / gross_profit_units
    } else {
        0.0
    };
    let net_usd = res.best_net_usd.unwrap_or(0.0);
    let est_net_profit_raw = if raw_to_usd_ratio > 0.0 {
        (net_usd / raw_to_usd_ratio).round() as u64
    } else {
        0
    };
    let scaled_profit = (est_net_profit_raw as f64 * 0.95).floor() as u64;
    let min_profit = scaled_profit.max(1);
    let deadline = (synth_wall_utc + 0.012 + 120.0) as u64;
    let max_block_number = sig.block_number + 2;

    let leg_a_arbplan_bytes = if meta_c.is_v3 {
        leg_a_bytes[12..32].to_vec()
    } else {
        leg_a_bytes.clone()
    };
    let leg_b_arbplan_bytes = if meta_e.is_v3 {
        leg_b_bytes[12..32].to_vec()
    } else {
        leg_b_bytes.clone()
    };

    let arb_executor_v1_calldata = encode_execute_arb(
        &leg_a_arbplan_bytes,
        &leg_b_arbplan_bytes,
        &quote.tok_quote,
        &quote.tok_base,
        quote.direction,
        quote.size_quote_units,
        min_profit,
        deadline,
        max_block_number,
    );

    let size_in_wei_val = crate::types::serialize_u256_js_safe(quote.size_quote_units);

    let arb_plan = serde_json::json!({
        "amountIn": size_in_wei_val,
        "deadline": deadline,
        "direction": quote.direction,
        "legA": format!("0x{}", hex::encode(&leg_a_arbplan_bytes)),
        "legB": format!("0x{}", hex::encode(&leg_b_arbplan_bytes)),
        "maxBlockNumber": max_block_number,
        "minProfit": min_profit,
        "tokenBase": format_address(&quote.tok_base),
        "tokenQuote": format_address(&quote.tok_quote),
    });

    let flashloan_asset = if quote.tok_quote == USDG_ADDRESS {
        "USDG"
    } else if quote.tok_quote == USDC_ADDRESS {
        "USDC"
    } else {
        "WETH"
    }
    .to_string();

    let flashloan_cap_u256 = if quote.tok_quote == USDG_ADDRESS || quote.tok_quote == USDC_ADDRESS {
        U256::from(48_000_000_000_000u64)
    } else {
        U256::from(19_000_000_000_000_000_000u128)
    };
    let flashloan_cap_wei = crate::types::serialize_u256_js_safe(flashloan_cap_u256);

    let mut w_ages = Vec::new();
    if let Some(b) = res.window_last_refresh_block_cheap {
        w_ages.push(sig.block_number.saturating_sub(b));
    }
    if let Some(b) = res.window_last_refresh_block_expensive {
        w_ages.push(sig.block_number.saturating_sub(b));
    }
    let local_window_age_blocks = w_ages.into_iter().max().unwrap_or(0);

    let gas_estimate_units = crate::pipeline::MEDIAN_GAS_USED;
    let base_fee = market_refs.base_fee_wei.unwrap_or(0);
    let eth_price = market_refs.eth_price_usd.unwrap_or(0.0);
    let gas_cost_usd = ((gas_estimate_units as f64) * (base_fee as f64) / 1e18) * eth_price;

    ShadowOrder {
        arb_executor_v1_calldata,
        arb_plan,
        arbplan_error: "".to_string(),
        base_fee_wei_source: market_refs.base_fee_source.clone(),
        coalesced_count: 0,
        detected_at_block: sig.block_number,
        direction: quote.direction,
        est_net_profit_usd: format_hex_float(net_usd),
        eth_price_usd_source: market_refs.eth_price_source_pool.clone(),
        eth_price_usd_used: format_hex_float(eth_price),
        excess_bps: format_hex_float(excess_bps),
        exec_sim_arb_v4_calldata: exec_sim_calldata,
        exec_sim_arb_v4_target: "".to_string(),
        fee_source_cheap,
        fee_source_expensive,
        fee_status: if fee_status_cheap == "VERIFIED" && fee_status_expensive == "VERIFIED" {
            "VERIFIED".to_string()
        } else {
            "UNVERIFIED".to_string()
        },
        fee_status_cheap,
        fee_status_expensive,
        flashloan_amount_wei: size_in_wei_val.clone(),
        flashloan_asset: flashloan_asset.clone(),
        flashloan_cap_wei,
        gap_bps: format_hex_float(sig.gap_bps),
        gas_cost_usd: format_hex_float(gas_cost_usd),
        gas_estimate_units,
        gas_price_wei: base_fee,
        gas_source: "reports/audit8/INCUMBENT_REALIZED.json:summary.median_gas_used=474834"
            .to_string(),
        gross_profit_usd: format_hex_float(gross_profit_usd),
        hurdle_bps: format_hex_float(hurdle_bps),
        is_hooked_cheap: false,
        is_hooked_expensive: false,
        l1_fee_modeled: false,
        l1_fee_usd: "0x0.0p+0".to_string(),
        lag_at_quote_raw: 0,
        lag_at_signal_raw: 0,
        lag_blocks_at_quote: 0,
        lag_blocks_at_signal: 0,
        local2_partial_grid_interior: res.partial_grid_reason.is_some()
            && rh_quote::prescreen::is_partial_grid_interior(res),
        local_window_age_blocks,
        notes: "".to_string(),
        pair_token0: format_address(&sig.pair.0),
        pair_token1: format_address(&sig.pair.1),
        pool_cheap: sig.pool_cheap.to_hex(),
        pool_expensive: sig.pool_expensive.to_hex(),
        pool_state_cheap_pre_quote: serialize_pool_state(st_c),
        pool_state_expensive_pre_quote: serialize_pool_state(st_e),
        quote_block_number_used: sig.block_number,
        quote_block_ref_mode: "hash".to_string(),
        quote_calldata: "".to_string(),
        quote_mode: "local2".to_string(),
        quote_model_cheap: quote.model_cheap,
        quote_model_expensive: quote.model_expensive,
        quote_raw_gross_profit_quote_units: crate::types::serialize_signed_u256_js_safe(quote.gross_profit_quote_units),
        quote_raw_leg1_out: crate::types::serialize_u256_js_safe(quote.leg1_out),
        quote_raw_leg2_out: crate::types::serialize_u256_js_safe(quote.leg2_out),
        quote_scheduler: "fifo".to_string(),
        quote_source: "local2".to_string(),
        ru_degrade_level_at_detection: 0,
        run_id: "oracle_replay".to_string(),
        run_mode: "replay".to_string(),
        schema_version: "r16-shadow0/1.0".to_string(),
        signal_log_index: idx,
        size_asset: flashloan_asset,
        size_in_wei: size_in_wei_val,
        state_block_cheap: inputs.state_block_cheap,
        state_block_expensive: inputs.state_block_expensive,
        submit_latency_ms_assumed: "0x1.8000000000000p+3".to_string(),
        target_block: sig.block_number,
        tax_cost_usd: format_hex_float(res.tax_cost_usd),
        tax_deficit_bps_cheap: format_hex_float(tax_status.deficit_bps_cheap.unwrap_or(0.0)),
        tax_deficit_bps_expensive: format_hex_float(tax_status.deficit_bps_expensive.unwrap_or(0.0)),
        tax_model: "CONSERVATIVE_BOTH_LEGS".to_string(),
        tax_status: tax_status.status.clone(),
        trigger_block: sig.block_number,
        venue_cheap,
        venue_expensive,
        verify_attempted: false,
        verify_gross_abs_diff: None,
        verify_gross_rel_diff: None,
        verify_leg1_abs_diff: None,
        verify_leg1_rel_diff: None,
        verify_leg2_abs_diff: None,
        verify_leg2_rel_diff: None,
        verify_match: None,
        verify_ok: None,
        verify_reason: "".to_string(),
        verify_state_basis_mismatch_possible: false,
        warmup: inputs.warmup,
    }
}


pub fn run_replay(config: &Config) -> Result<CompareStats, String> {
    if config.quote_mode == QuoteMode::BlockFinal {
        if config.decisions.is_some() == config.oracle.is_some() {
            return Err("block-final requires exactly one of --decisions or --oracle".to_string());
        }
        return run_block_final_offline(config).map(|s| s.to_compare_stats());
    }
    if config.decisions.is_some() && config.oracle.is_none() {
        return run_check_decisions(config).map(|s| s.to_compare_stats());
    }

    let watchlist = load_watchlist(&config.watchlist)?;

    let tape_rpc: Option<Box<dyn crate::rpc::RpcClient + Send>> = config
        .tape
        .as_ref()
        .map(TapeRpc::from_file)
        .transpose()
        .map_err(|e| format!("Tape load error: {e}"))?
        .map(|mut t| {
            t.record_calls = false;
            let b: Box<dyn crate::rpc::RpcClient + Send> = Box::new(t);
            b
        });

    let pair_persistence = config
        .pair_persistence
        .as_ref()
        .map(PairPersistenceTable::load_from_file)
        .transpose()
        .map_err(|e| format!("Pair persistence load error: {e}"))?
        .unwrap_or_default();

    let mut tax_cache = config
        .tax_cache
        .as_ref()
        .map(TaxCache::load_from_file)
        .transpose()
        .map_err(|e| format!("Tax cache load error: {e}"))?
        .unwrap_or_default();

    // Corpus header (`_corpus_meta`): an INPUT of the oracle run, not a per-call tape fact.
    let corpus_meta = read_corpus_meta(&config.corpus)?;
    if let Some(created_utc) = corpus_meta.as_ref().and_then(|m| m.created_utc.as_deref()) {
        if let Some(replay_epoch_s) = crate::loader::parse_rfc3339_utc_epoch(created_utc) {
            tax_cache = tax_cache.with_deterministic_clock(replay_epoch_s as u64);
        }
    }
    let eth_price_seed = config
        .eth_price_usd
        .or(corpus_meta.as_ref().and_then(|m| m.eth_price_usd));

    let mut dump_orders_writer = if let Some(path) = &config.dump_orders {
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let f = std::fs::File::create(path)
            .map_err(|e| format!("Failed to create dump_orders file {}: {}", path.display(), e))?;
        Some(std::io::BufWriter::new(f))
    } else {
        None
    };

    let mut pl = Pipeline::new(
        config,
        &watchlist,
        tape_rpc,
        tax_cache,
        pair_persistence,
        eth_price_seed,
    );

    // Eager bootstrap (oracle `run_eager_bootstrap`): pinned block = `_peek_corpus_first_block`
    // semantics (meta.bootstrap_pinned_block, else meta.from_block, else the first log's block).
    if pl.rpc.is_some() {
        let first_block = match corpus_meta.as_ref().and_then(|m| m.bootstrap_pinned_block.or(m.from_block)) {
            Some(b) => Some(b),
            None => peek_corpus_first_block(&config.corpus)?,
        };
        if let Some(fb) = first_block.filter(|&b| b > 0) {
            pl.run_eager_bootstrap(fb);
            let initialized = pl.lss.windows.values().filter(|w| w.window.initialized).count();
            eprintln!(
                "eager bootstrap pinned at {fb}: pools={} windows={} initialized={} tape_miss={}",
                pl.scheduler_stats.eager_attempted,
                pl.lss.windows.len(),
                initialized,
                pl.tape_miss_count()
            );
        }
    }

    let corpus_file = open_reader(&config.corpus)?;
    let mut corpus_reader = CorpusReader::new(corpus_file);

    let oracle_path = config
        .oracle
        .as_ref()
        .ok_or_else(|| "Missing either --oracle or --decisions".to_string())?;
    let oracle_file = open_reader(oracle_path)?;
    let mut oracle_reader = OracleReader::new(oracle_file);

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
                pl.stats.logs_total += 1;
                let decoded_log = raw_log
                    .decode()
                    .map_err(|e| format!("Failed to decode log at index {}: {}", log_idx, e))?;
                let blk = decoded_log.block;
                let idx = decoded_log.log_index;
                let log_pool = Pipeline::log_pool_id(&decoded_log);

                let outcome = pl.handle_log(&decoded_log);
                let stats = &mut pl.stats;
                match outcome {
                    LogOutcome::FeeAdjustment | LogOutcome::Liquidity => {
                        stats.fee_or_liquidity_events += 1;
                        if orc.applied {
                            stats.applied_matches += 1;
                        } else {
                            stats.applied_mismatches += 1;
                            stats.record_category(MismatchCategory::APPLIED_MISMATCH);
                        }
                        compare_pool_state(
                            pl.store.states.get(&log_pool),
                            orc.pool_state_after.as_ref(),
                            orc.i,
                            blk,
                            idx,
                            stats,
                            &mut mismatches,
                            config.max_mismatches,
                        );
                        compare_signals(
                            &[],
                            &orc.signals,
                            orc.i,
                            blk,
                            idx,
                            stats,
                            &mut mismatches,
                            config.max_mismatches,
                        );
                    }
                    LogOutcome::NotApplied { reason } => {
                        if !orc.applied {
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
                                        "applied mismatch: rust=false, oracle={}",
                                        orc.applied
                                    ),
                                    rust_side: serde_json::json!({ "applied": false }),
                                    oracle_side: serde_json::json!({ "applied": orc.applied }),
                                });
                            }
                        }
                        if let Some(orc_sr) = &orc.skip_reason {
                            if orc_sr == reason {
                                stats.skip_reason_matches += 1;
                            } else {
                                stats.skip_reason_mismatches += 1;
                                stats.record_category(MismatchCategory::SKIP_REASON_MISMATCH);
                            }
                        }
                        compare_pool_state(
                            pl.store.states.get(&log_pool),
                            orc.pool_state_after.as_ref(),
                            orc.i,
                            blk,
                            idx,
                            stats,
                            &mut mismatches,
                            config.max_mismatches,
                        );
                        compare_signals(
                            &[],
                            &orc.signals,
                            orc.i,
                            blk,
                            idx,
                            stats,
                            &mut mismatches,
                            config.max_mismatches,
                        );
                    }
                    LogOutcome::Applied { pool, signals } => {
                        if orc.applied {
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
                                        "applied mismatch: rust=true, oracle={}",
                                        orc.applied
                                    ),
                                    rust_side: serde_json::json!({ "applied": true }),
                                    oracle_side: serde_json::json!({ "applied": orc.applied }),
                                });
                            }
                        }
                        compare_pool_state(
                            pl.store.states.get(&pool),
                            orc.pool_state_after.as_ref(),
                            orc.i,
                            blk,
                            idx,
                            stats,
                            &mut mismatches,
                            config.max_mismatches,
                        );
                        if let Some(w) = &mut dump_orders_writer {
                            use std::io::Write;
                            for rs in &signals {
                                if rs.gate_outcome == "order" && rs.order.is_some() {
                                    let line_obj = serde_json::json!({
                                        "i": orc.i,
                                        "block": blk,
                                        "log_index": idx,
                                        "pool_cheap": rs.signal.pool_cheap.to_hex(),
                                        "pool_expensive": rs.signal.pool_expensive.to_hex(),
                                        "gate_outcome": "order",
                                        "estimate": &rs.estimate,
                                        "order": &rs.order,
                                    });
                                    let _ = writeln!(w, "{}", serde_json::to_string(&line_obj).unwrap());
                                }
                            }
                        }
                        compare_signals(
                            &signals,
                            &orc.signals,
                            orc.i,
                            blk,
                            idx,
                            stats,
                            &mut mismatches,
                            config.max_mismatches,
                        );
                    }
                }

                pl.stats.logs_compared += 1;
                log_idx += 1;
            }
        }
    }

    if let Some(mut w) = dump_orders_writer {
        use std::io::Write;
        let _ = w.flush();
    }

    pl.finalize_stats();
    if let Some(rpc) = &pl.rpc {
        if let Some(summary) = rpc.tape_summary() {
            eprintln!("{summary}");
        }
    }
    eprintln!("scheduler: {:?}", pl.scheduler_stats);

    write_reports(&config.out, &pl.stats, &mismatches)?;
    Ok(std::mem::take(&mut pl.stats))
}

#[derive(Debug, Clone, Default)]
pub struct CheckDecisionsStats {
    pub logs_total: u64,
    pub logs_matched: u64,
    pub signals_total: u64,
    pub signals_matched: u64,
    pub gate_outcome_matches: u64,
    pub estimate_matches: u64,
    pub order_matches: u64,
    pub tape_miss_count: u64,
    pub tape_fallback_count: u64,
    pub tape_fallback_rate: f64,
    /// Offline block-final pairs whose exposed PairEvaluationOutcome is Unknown.
    pub unknown_pair_count: u64,
    /// Effective startup monotonic clock (ns) check-determinism installed on the pipeline.
    pub startup_mono_ns: Option<u64>,
    /// True when `startup_mono_ns` was estimated (corpus meta lacked an exact value).
    pub startup_clock_approximate: bool,
}

impl CheckDecisionsStats {
    pub fn to_compare_stats(&self) -> CompareStats {
        CompareStats {
            logs_total: self.logs_total,
            logs_compared: self.logs_total,
            applied_matches: self.logs_matched,
            signal_exact_matches: self.signals_matched,
            gate_outcome_matches: self.gate_outcome_matches,
            order_exact_matches: self.order_matches,
            tape_miss_count: self.tape_miss_count,
            ..Default::default()
        }
    }
}

#[doc(hidden)]
#[derive(serde::Serialize, serde::Deserialize, Debug, PartialEq)]
pub struct DecisionSignalLine {
    pool_cheap: String,
    pool_expensive: String,
    gate_outcome: String,
    #[serde(default)]
    estimate: Option<serde_json::Value>,
    #[serde(default)]
    order: Option<serde_json::Value>,
}

#[doc(hidden)]
#[derive(serde::Serialize, serde::Deserialize, Debug, PartialEq)]
pub struct DecisionLine {
    block: u64,
    #[serde(rename = "logIndex")]
    log_index: u64,
    #[serde(default)]
    #[allow(dead_code)]
    recv_ns: u64,
    applied: bool,
    #[serde(default)]
    skip_reason: Option<String>,
    #[serde(default)]
    signals: Vec<DecisionSignalLine>,
    #[serde(default)]
    applied_jobs: Vec<crate::pipeline::AppliedJob>,
}

#[derive(Clone)]
struct OldBlockSignal {
    source: String,
    log_index: u64,
    tx_index: u64,
    tx_hash: String,
    pool_cheap: String,
    pool_expensive: String,
    gate_outcome: String,
    estimate: Option<serde_json::Value>,
    order: Option<serde_json::Value>,
    raw_signal: serde_json::Value,
}

enum BlockFinalOldRow {
    Decisions(DecisionLine),
    Oracle(crate::types::OracleRecord),
}

/// Serialize a pool state to a JSON value for diagnostics.
fn pool_state_to_diag(st: Option<&rh_core::amm_state::PoolState>) -> serde_json::Value {
    match st {
        None => serde_json::Value::Null,
        Some(s) => serde_json::to_value(s).unwrap_or(serde_json::Value::Null),
    }
}

/// Serialize window state to a JSON value for diagnostics.
fn window_state_to_diag(win: Option<&crate::window::LocalWindow>) -> serde_json::Value {
    match win {
        None => serde_json::json!({"present": false}),
        Some(w) => {
            let lw = &w.window;
            serde_json::json!({
                "present": true,
                "initialized": lw.initialized,
                "tick": lw.tick,
                "liquidity": lw.liquidity.map(|l| l.to_string()),
                "sqrt_price_x96": lw.sqrt_price_x96.map(|p| p.to_string()),
                "fee_pips": lw.fee_pips,
                "onchain_fee_pips": lw.onchain_fee_pips,
                "fee_source": lw.fee_source,
                "tick_spacing": lw.tick_spacing,
                "last_refresh_block": lw.last_refresh_block,
                "last_refresh_monotonic_ns": lw.last_refresh_monotonic_ns,
                "applied_event_max_block": lw.applied_event_max_block,
                "pinned_block": lw.pinned_block,
                "init_reason": lw.init_reason,
                "revision": lw.revision,
                "last_fee_event_id": w.last_fee_event_id.map(|(blk, li)| serde_json::json!({"block": blk, "log_index": li})),
            })
        }
    }
}

/// Write divergence.json to out dir on first mismatch.
fn write_divergence_json(
    out_dir: &std::path::Path,
    log_idx: u64,
    blk: u64,
    idx: u64,
    recorded_line_str: &str,
    actual_applied: bool,
    actual_skip_reason: Option<&str>,
    actual_signals: &[crate::compare::ReplaySignal],
    mismatch_reason: &str,
    pl: &crate::pipeline::Pipeline<'_>,
    recent_recorded_jobs: &std::collections::VecDeque<(u64, Vec<crate::pipeline::AppliedJob>)>,
    recent_replay_jobs: &std::collections::VecDeque<(u64, Vec<crate::pipeline::AppliedJob>)>,
) {
    let log_pool = actual_signals.first().map(|log| log.signal.pool_cheap);

    // Collect pool states for all pools involved in signals + the log pool
    let mut pool_states = serde_json::json!({});
    let mut window_states = serde_json::json!({});

    // Extra signal pools (the replayed extra signals if count mismatch)
    for rs in actual_signals {
        let ck = rs.signal.pool_cheap.to_hex();
        let ek = rs.signal.pool_expensive.to_hex();
        for pid in [rs.signal.pool_cheap, rs.signal.pool_expensive] {
            let k = pid.to_hex();
            pool_states[&k] = pool_state_to_diag(pl.store.states.get(&pid));
            let win_key = crate::window::canonical_pool_key(&k);
            window_states[&k] = window_state_to_diag(pl.lss.windows.get(&win_key));
        }
        let _ = ck;
        let _ = ek;
    }

    // Log's pool
    if let Some(lp) = log_pool {
        let k = lp.to_hex();
        if pool_states.get(&k).is_none() {
            pool_states[&k] = pool_state_to_diag(pl.store.states.get(&lp));
            let win_key = crate::window::canonical_pool_key(&k);
            window_states[&k] = window_state_to_diag(pl.lss.windows.get(&win_key));
        }
    }

    // Gate/estimate trace for each replayed extra signal
    let signal_traces: Vec<serde_json::Value> = actual_signals.iter().map(|rs| {
        serde_json::json!({
            "pool_cheap": rs.signal.pool_cheap.to_hex(),
            "pool_expensive": rs.signal.pool_expensive.to_hex(),
            "gate_outcome": rs.gate_outcome,
            "gap_bps": rs.signal.gap_bps,
            "hurdle_bps": rs.signal.hurdle_bps,
            "excess_bps": rs.signal.excess_bps,
            "fee_cheap_bps": rs.signal.fee_cheap_bps,
            "fee_expensive_bps": rs.signal.fee_expensive_bps,
            "estimate": rs.estimate,
            "order_present": rs.order.is_some(),
        })
    }).collect();

    let recent_rec: Vec<serde_json::Value> = recent_recorded_jobs.iter().map(|(li, jobs)| {
        serde_json::json!({"log_idx": li, "jobs": serde_json::to_value(jobs).unwrap_or_default()})
    }).collect();
    let recent_rpl: Vec<serde_json::Value> = recent_replay_jobs.iter().map(|(li, jobs)| {
        serde_json::json!({"log_idx": li, "jobs": serde_json::to_value(jobs).unwrap_or_default()})
    }).collect();

    let diag = serde_json::json!({
        "mismatch_reason": mismatch_reason,
        "log_idx": log_idx,
        "block": blk,
        "log_index": idx,
        "recorded_decision": recorded_line_str,
        "replayed_decision": {
            "applied": actual_applied,
            "skip_reason": actual_skip_reason,
            "signals_count": actual_signals.len(),
        },
        "replayed_signal_traces": signal_traces,
        "pool_states_at_mismatch": pool_states,
        "window_states_at_mismatch": window_states,
        "last_200_recorded_applied_jobs": recent_rec,
        "last_200_replay_applied_jobs": recent_rpl,
    });

    let div_path = out_dir.join("divergence.json");
    let json_str = serde_json::to_string_pretty(&diag).unwrap_or_else(|e| format!("{{\"error\":\"{e}\"}}"));
    if let Err(e) = std::fs::write(&div_path, &json_str) {
        eprintln!("[CheckDeterminism] WARNING: Failed to write divergence.json: {e}");
    } else {
        eprintln!("[CheckDeterminism] divergence.json written to {}", div_path.display());
    }
}

pub fn run_check_decisions(config: &Config) -> Result<CheckDecisionsStats, String> {
    let decisions_path = config
        .decisions
        .as_ref()
        .ok_or_else(|| "Missing --decisions flag for determinism check".to_string())?;

    let watchlist = load_watchlist(&config.watchlist)
        .map_err(|e| format!("Failed to load watchlist from {}: {e}", config.watchlist.display()))?;

    let tape_rpc: Option<Box<dyn RpcClient + Send>> = match &config.tape {
        Some(tape_path) => {
            let tr = TapeRpc::from_file(tape_path)
                .map_err(|e| format!("Tape load error from {}: {e}", tape_path.display()))?;
            Some(Box::new(tr))
        }
        None => None,
    };

    let pair_persistence = config
        .pair_persistence
        .as_ref()
        .map(PairPersistenceTable::load_from_file)
        .transpose()
        .map_err(|e| format!("Pair persistence load error: {e}"))?
        .unwrap_or_default();

    let mut tax_cache = config
        .tax_cache
        .as_ref()
        .map(TaxCache::load_from_file)
        .transpose()
        .map_err(|e| format!("Tax cache load error: {e}"))?
        .unwrap_or_default();

    let corpus_meta = read_corpus_meta(&config.corpus)?;
    if let Some(created_utc) = corpus_meta.as_ref().and_then(|m| m.created_utc.as_deref()) {
        if let Some(replay_epoch_s) = crate::loader::parse_rfc3339_utc_epoch(created_utc) {
            tax_cache = tax_cache.with_deterministic_clock(replay_epoch_s as u64);
        }
    }
    let eth_price_seed = config
        .eth_price_usd
        .or(corpus_meta.as_ref().and_then(|m| m.eth_price_usd));

    let mut pl = Pipeline::new(
        config,
        &watchlist,
        tape_rpc,
        tax_cache,
        pair_persistence,
        eth_price_seed,
    );

    // Live-shadow recordings: the startup eager windows were built by workers with now_ns = 0 and
    // installed at the engine's startup monotonic clock. Reproduce that clock (exact when the corpus
    // meta carries `startup_mono_ns`; otherwise estimated from `created_utc` mapped through the
    // first log's recv_wall/recv_ns, which is the END of the startup drain, so >= the true value).
    let first_recv = peek_corpus_first_recv(&config.corpus)?;
    let (startup_mono_ns, approximate) = resolve_startup_mono_ns(
        corpus_meta.as_ref().and_then(|m| m.startup_mono_ns),
        corpus_meta
            .as_ref()
            .and_then(|m| m.created_utc.as_deref())
            .and_then(parse_rfc3339_utc_epoch),
        first_recv,
    )?;
    if approximate {
        eprintln!(
            "[CheckDeterminism] corpus meta has no startup_mono_ns; estimated {} from created_utc (approximate)",
            startup_mono_ns
        );
    }
    pl.startup_mono_ns = Some(startup_mono_ns);

    // Initial pinned eager bootstrap if in replay mode
    if pl.rpc.is_some() {
        let first_block = match corpus_meta.as_ref().and_then(|m| m.bootstrap_pinned_block.or(m.from_block)) {
            Some(b) => Some(b),
            None => peek_corpus_first_block(&config.corpus)?,
        };
        if let Some(fb) = first_block.filter(|&b| b > 0) {
            pl.run_eager_bootstrap(fb);
            let initialized = pl.lss.windows.values().filter(|w| w.window.initialized).count();
            eprintln!(
                "eager bootstrap pinned at {fb}: pools={} windows={} initialized={} tape_miss={}",
                pl.scheduler_stats.eager_attempted,
                pl.lss.windows.len(),
                initialized,
                pl.tape_miss_count()
            );
        }
    }

    pl.scheduled_apply_mode = true;

    let corpus_file = open_reader(&config.corpus)?;
    let mut corpus_reader = CorpusReader::new(corpus_file);

    let decisions_file = open_reader(decisions_path)?;
    let mut decision_lines = decisions_file.lines();

    let mut stats = CheckDecisionsStats {
        startup_mono_ns: Some(startup_mono_ns),
        startup_clock_approximate: approximate,
        ..Default::default()
    };
    let mut log_idx = 0u64;

    // Ring buffers for last 200 logs of applied_jobs (recording side and replay side)
    const RING_SIZE: usize = 200;
    let mut recent_recorded_jobs: std::collections::VecDeque<(u64, Vec<crate::pipeline::AppliedJob>)> = std::collections::VecDeque::with_capacity(RING_SIZE + 1);
    let mut recent_replay_jobs: std::collections::VecDeque<(u64, Vec<crate::pipeline::AppliedJob>)> = std::collections::VecDeque::with_capacity(RING_SIZE + 1);

    // Ensure out dir exists for divergence.json
    let out_dir = &config.out;
    if !out_dir.as_os_str().is_empty() {
        let _ = std::fs::create_dir_all(out_dir);
    }

    loop {
        // stop_after_log support
        if let Some(limit) = config.stop_after_log {
            if log_idx >= limit {
                eprintln!("[CheckDeterminism] Stopped at log {log_idx} (--stop-after-log {limit})");
                break;
            }
        }

        let raw_log_opt = corpus_reader.next_log()?;
        let dec_line_opt = decision_lines.next();

        match (raw_log_opt, dec_line_opt) {
            (None, None) => break,
            (Some(_), None) => {
                return Err(format!(
                    "Corpus has more records than decisions file (stopped at log index {log_idx})"
                ));
            }
            (None, Some(_)) => {
                return Err(format!(
                    "Decisions file has more records than Corpus (stopped at log index {log_idx})"
                ));
            }
            (Some(raw_log), Some(line_res)) => {
                let line_str: String = line_res.map_err(|e: std::io::Error| format!("Failed reading decision line: {e}"))?;
                if line_str.trim().is_empty() {
                    continue;
                }
                let dec: DecisionLine = serde_json::from_str(&line_str)
                    .map_err(|e| format!("Failed to parse decision line {log_idx}: {e}"))?;

                let decoded_log = raw_log
                    .decode()
                    .map_err(|e| format!("Failed to decode log at index {log_idx}: {e}"))?;
                let blk = decoded_log.block;
                let idx = decoded_log.log_index;

                if dec.block != blk || dec.log_index != idx {
                    return Err(format!(
                        "Log index mismatch at index {log_idx}: expected block={blk} log_index={idx}, got decision block={} log_index={}",
                        dec.block, dec.log_index
                    ));
                }

                // dump_state_at_log support: write a state snapshot before handling this log
                if config.dump_state_at_log == Some(log_idx) && !out_dir.as_os_str().is_empty() {
                    let snap_path = out_dir.join(format!("state_at_log_{log_idx}.json"));
                    let snap = serde_json::json!({
                        "log_idx": log_idx,
                        "block": blk,
                        "log_index": idx,
                        "pool_states": pl.store.states.iter().map(|(k, v)| {
                            (k.to_hex(), serde_json::to_value(v).unwrap_or_default())
                        }).collect::<std::collections::HashMap<_,_>>(),
                        "window_states": pl.lss.windows.iter().map(|(k, v)| {
                            (k.clone(), window_state_to_diag(Some(v)))
                        }).collect::<std::collections::HashMap<_,_>>(),
                        "market_refs": {
                            "eth_price_usd": pl.market.eth_price_usd,
                            "base_fee_wei": pl.market.base_fee_wei,
                        },
                    });
                    let snap_str = serde_json::to_string_pretty(&snap).unwrap_or_default();
                    if let Err(e) = std::fs::write(&snap_path, &snap_str) {
                        eprintln!("[CheckDeterminism] WARNING: Failed to write state snapshot: {e}");
                    } else {
                        eprintln!("[CheckDeterminism] State snapshot written to {}", snap_path.display());
                    }
                }

                // Track recording-side applied_jobs in ring buffer
                let rec_jobs = dec.applied_jobs.clone();
                recent_recorded_jobs.push_back((log_idx, rec_jobs));
                if recent_recorded_jobs.len() > RING_SIZE {
                    recent_recorded_jobs.pop_front();
                }

                pl.pending_apply_jobs = dec.applied_jobs;
                let outcome = pl.handle_log(&decoded_log);
                let (actual_applied, actual_skip_reason, actual_signals) = match outcome {
                    LogOutcome::Applied { signals, .. } => (true, None, signals),
                    LogOutcome::NotApplied { reason } => (false, Some(reason.to_string()), Vec::new()),
                    LogOutcome::FeeAdjustment => (true, None, Vec::new()),
                    LogOutcome::Liquidity => (true, None, Vec::new()),
                };

                // Track replay-side applied_jobs in ring buffer
                {
                    let replay_jobs = pl.take_applied_jobs();
                    recent_replay_jobs.push_back((log_idx, replay_jobs));
                    if recent_replay_jobs.len() > RING_SIZE {
                        recent_replay_jobs.pop_front();
                    }
                }

                if dec.applied != actual_applied {
                    let reason = format!(
                        "Applied mismatch at log {log_idx} (block {blk}, logIndex {idx}): recorded applied={}, replayed applied={}",
                        dec.applied, actual_applied
                    );
                    if !out_dir.as_os_str().is_empty() {
                        write_divergence_json(
                            out_dir, log_idx, blk, idx, &line_str,
                            actual_applied, actual_skip_reason.as_deref(), &actual_signals,
                            &reason, &pl, &recent_recorded_jobs, &recent_replay_jobs,
                        );
                    }
                    return Err(reason);
                }

                if dec.skip_reason != actual_skip_reason {
                    let reason = format!(
                        "Skip reason mismatch at log {log_idx} (block {blk}, logIndex {idx}): recorded={:?}, replayed={:?}",
                        dec.skip_reason, actual_skip_reason
                    );
                    if !out_dir.as_os_str().is_empty() {
                        write_divergence_json(
                            out_dir, log_idx, blk, idx, &line_str,
                            actual_applied, actual_skip_reason.as_deref(), &actual_signals,
                            &reason, &pl, &recent_recorded_jobs, &recent_replay_jobs,
                        );
                    }
                    return Err(reason);
                }

                if dec.signals.len() != actual_signals.len() {
                    let reason = format!(
                        "Signals count mismatch at log {log_idx} (block {blk}, logIndex {idx}): recorded={}, replayed={}",
                        dec.signals.len(),
                        actual_signals.len()
                    );
                    if !out_dir.as_os_str().is_empty() {
                        write_divergence_json(
                            out_dir, log_idx, blk, idx, &line_str,
                            actual_applied, actual_skip_reason.as_deref(), &actual_signals,
                            &reason, &pl, &recent_recorded_jobs, &recent_replay_jobs,
                        );
                    }
                    return Err(reason);
                }

                let mut inner_mismatch: Option<String> = None;
                for (s_idx, (exp_sig, act_sig)) in dec.signals.iter().zip(actual_signals.iter()).enumerate() {
                    let act_cheap = act_sig.signal.pool_cheap.to_hex();
                    let act_expensive = act_sig.signal.pool_expensive.to_hex();

                    if exp_sig.pool_cheap != act_cheap || exp_sig.pool_expensive != act_expensive {
                        inner_mismatch = Some(format!(
                            "Signal pair mismatch at log {log_idx} sig {s_idx}: recorded {}/{}, replayed {}/{}",
                            exp_sig.pool_cheap, exp_sig.pool_expensive, act_cheap, act_expensive
                        ));
                        break;
                    }

                    if exp_sig.gate_outcome != act_sig.gate_outcome {
                        inner_mismatch = Some(format!(
                            "Gate outcome mismatch at log {log_idx} sig {s_idx}: recorded={}, replayed={}",
                            exp_sig.gate_outcome, act_sig.gate_outcome
                        ));
                        break;
                    }

                    if exp_sig.estimate != act_sig.estimate {
                        inner_mismatch = Some(format!(
                            "Estimate mismatch at log {log_idx} sig {s_idx}:\nrecorded: {:?}\nreplayed: {:?}",
                            exp_sig.estimate, act_sig.estimate
                        ));
                        break;
                    }

                    if exp_sig.order != act_sig.order {
                        inner_mismatch = Some(format!(
                            "Order mismatch at log {log_idx} sig {s_idx}:\nrecorded: {:?}\nreplayed: {:?}",
                            exp_sig.order, act_sig.order
                        ));
                        break;
                    }

                    stats.signals_matched += 1;
                    stats.gate_outcome_matches += 1;
                    if act_sig.estimate.is_some() {
                        stats.estimate_matches += 1;
                    }
                    if act_sig.order.is_some() {
                        stats.order_matches += 1;
                    }
                }

                if let Some(reason) = inner_mismatch {
                    if !out_dir.as_os_str().is_empty() {
                        write_divergence_json(
                            out_dir, log_idx, blk, idx, &line_str,
                            actual_applied, actual_skip_reason.as_deref(), &actual_signals,
                            &reason, &pl, &recent_recorded_jobs, &recent_replay_jobs,
                        );
                    }
                    return Err(reason);
                }

                stats.logs_total += 1;
                stats.logs_matched += 1;
                stats.signals_total += actual_signals.len() as u64;
                log_idx += 1;
            }
        }
    }

    pl.finalize_stats();
    stats.tape_miss_count = pl.tape_miss_count();
    if stats.tape_miss_count > 0 {
        return Err(format!(
            "Determinism check failed: {} tape misses encountered!",
            stats.tape_miss_count
        ));
    }

    let (tape_fallbacks, tape_lookups) = pl.tape_fallback_stats();
    let tape_has_ids = pl.tape_has_ids();
    let fallback_rate = if tape_lookups > 0 {
        tape_fallbacks as f64 / tape_lookups as f64
    } else {
        0.0
    };
    stats.tape_fallback_count = tape_fallbacks;
    stats.tape_fallback_rate = fallback_rate;

    println!(
        "  Tape fallbacks: {} / {} (rate: {:.4}{})",
        tape_fallbacks,
        tape_lookups,
        fallback_rate,
        if tape_has_ids { "" } else { ", id-less tape" }
    );

    if tape_has_ids && fallback_rate > config.max_tape_fallback_rate {
        return Err(format!(
            "Determinism check failed: tape lookup fallback rate {:.4} ({} / {}) exceeds threshold {:.4}!",
            fallback_rate, tape_fallbacks, tape_lookups, config.max_tape_fallback_rate
        ));
    }

    println!("[Determinism Check] PASSED exact reproduction:");
    println!("  Logs verified: {} / {}", stats.logs_matched, stats.logs_total);
    println!("  Signals verified: {} / {}", stats.signals_matched, stats.signals_total);
    println!("  Gate outcome matches: {}", stats.gate_outcome_matches);
    println!("  Estimate matches: {}", stats.estimate_matches);
    println!("  Order matches: {}", stats.order_matches);
    println!("  Tape misses: {}", stats.tape_miss_count);
    println!(
        "  Tape fallbacks: {} / {} (rate: {:.4})",
        tape_fallbacks, tape_lookups, fallback_rate
    );

    Ok(stats)
}

/// Replays a frozen, filtered corpus by explicit offline subset block seals. Oracle-only input
/// cannot establish the applied-job schedule, so it emits an explicit incomplete artifact and
/// never evaluates a fabricated empty schedule.
pub fn run_block_final_offline(config: &Config) -> Result<CheckDecisionsStats, String> {
    run_block_final_offline_split(config, false)
}

/// Explicit offline acceptance interface. Hot-only is incomplete without background scanning.
pub fn run_block_final_offline_split(config: &Config, hot_only: bool) -> Result<CheckDecisionsStats, String> {
    use crate::block_batch::{BlockBatchBuffer, BufferedLog, OfflineCorpusSeal};
    use crate::types::parse_b256;
    use std::io::{BufRead, Write};

    if config.decisions.is_some() == config.oracle.is_some() {
        return Err("block-final requires exactly one of --decisions or --oracle".to_string());
    }
    let schedule_status=if config.decisions.is_some() {"conditional_recorded_jobs"} else {"UNKNOWN_ORACLE_HAS_NO_RECORDED_APPLIED_JOBS"};
    if config.out.as_os_str().is_empty() {
        return Err("block-final requires a new non-empty --out directory".to_string());
    }
    std::fs::create_dir_all(&config.out).map_err(|e| format!("create output: {e}"))?;
    std::fs::write(config.out.join("t023c_scan_mode.json"), serde_json::to_vec_pretty(&serde_json::json!({
        "hot_only":hot_only,"background_status":"NOT_RUN","scope":"offline_acceptance_only",
        "canonical_completeness":"UNKNOWN","completion_scope":"corpus_subset_final"
    })).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
    if let Some(oracle_path) = &config.oracle {
        let corpus_sha = hex::encode(Sha256::digest(std::fs::read(&config.corpus)
            .map_err(|e| format!("read corpus for SHA-256: {e}"))?));
        let oracle_sha = hex::encode(Sha256::digest(std::fs::read(oracle_path)
            .map_err(|e| format!("read oracle for SHA-256: {e}"))?));
        let summary = serde_json::json!({
            "evaluation_mode":"block-final", "completion_scope":"corpus_subset_final",
            "canonical_completeness":"UNKNOWN", "schedule":"UNKNOWN_ORACLE_HAS_NO_RECORDED_APPLIED_JOBS",
            "evaluation_performed":false, "orders_status":"INCOMPLETE_UNKNOWN_SCHEDULE_NO_RECORDED_APPLIED_JOBS",
            "financial_status":"UNKNOWN_NO_EVALUATION", "corpus_sha256":corpus_sha,
            "oracle_sha256":oracle_sha, "reason":"oracle input has no recorded applied_jobs; empty jobs are not substituted",
            "orders":null, "signals":null, "tape_misses":null, "tape_lookups":null,
            "tape_fallbacks":null, "tape_fallback_status":"UNKNOWN_NOT_EVALUATED"
        });
        for name in ["final_states.jsonl", "final_pairs.jsonl", "diagnostics.jsonl", "orders.jsonl", "raw_diff.jsonl"] {
            let record = serde_json::json!({"status":"UNKNOWN", "reason":"block-final evaluation unavailable without recorded applied_jobs", "scope":"corpus_subset_final"});
            std::fs::write(config.out.join(name), format!("{}\n", record)).map_err(|e| format!("write incomplete {name}: {e}"))?;
        }
        std::fs::write(config.out.join("summary.json"), serde_json::to_vec_pretty(&summary).map_err(|e| e.to_string())?)
            .map_err(|e| format!("write incomplete summary: {e}"))?;
        return Err(format!("block-final unsupported: oracle lacks recorded applied_jobs; explicit incomplete artifacts retained at {}", config.out.display()));
    }
    let tape_inputs = tape_input_manifest(config.tape.as_deref())?;
    let watchlist = load_watchlist(&config.watchlist)?;
    let tape_rpc: Option<Box<dyn RpcClient + Send>> = config.tape.as_ref()
        .map(TapeRpc::from_file).transpose().map_err(|e| format!("Tape load error: {e}"))?
        .map(|t| Box::new(t) as Box<dyn RpcClient + Send>);
    let pair_persistence = config.pair_persistence.as_ref().map(PairPersistenceTable::load_from_file)
        .transpose().map_err(|e| format!("Pair persistence load error: {e}"))?.unwrap_or_default();
    let mut tax_cache = config.tax_cache.as_ref().map(TaxCache::load_from_file)
        .transpose().map_err(|e| format!("Tax cache load error: {e}"))?.unwrap_or_default();
    let corpus_meta = read_corpus_meta(&config.corpus)?;
    if let Some(created_utc) = corpus_meta.as_ref().and_then(|m| m.created_utc.as_deref()) {
        if let Some(replay_epoch_s) = crate::loader::parse_rfc3339_utc_epoch(created_utc) {
            tax_cache = tax_cache.with_deterministic_clock(replay_epoch_s as u64);
        }
    }
    let eth_price_seed = config.eth_price_usd.or(corpus_meta.as_ref().and_then(|m| m.eth_price_usd));
    let mut pl = Pipeline::new(config, &watchlist, tape_rpc, tax_cache, pair_persistence, eth_price_seed);
    pl.set_split_scan_enabled(hot_only);
    let first_recv = peek_corpus_first_recv(&config.corpus)?;
    let (startup_mono_ns, approximate) = resolve_startup_mono_ns(
        corpus_meta.as_ref().and_then(|m| m.startup_mono_ns),
        corpus_meta.as_ref().and_then(|m| m.created_utc.as_deref()).and_then(parse_rfc3339_utc_epoch),
        first_recv,
    )?;
    pl.startup_mono_ns = Some(startup_mono_ns);
    if pl.rpc.is_some() {
        let first_block = corpus_meta.as_ref().and_then(|m| m.bootstrap_pinned_block.or(m.from_block))
            .map(Some).unwrap_or(peek_corpus_first_block(&config.corpus)?);
        if let Some(block) = first_block.filter(|b| *b > 0) { pl.run_eager_bootstrap(block); }
    }
    pl.scheduled_apply_mode = true;

    let mut hasher = Sha256::new();
    let input_bytes = std::fs::read(&config.corpus).map_err(|e| format!("read corpus for SHA-256: {e}"))?;
    hasher.update(input_bytes);
    let input_sha = hex::encode(hasher.finalize());
    let decisions_sha=config.decisions.as_ref().map(|path| {
        std::fs::read(path).map(|bytes|hex::encode(Sha256::digest(bytes))).map_err(|e|format!("read decisions for SHA-256: {e}"))
    }).transpose()?;
    let oracle_sha=config.oracle.as_ref().map(|path| {
        std::fs::read(path).map(|bytes|hex::encode(Sha256::digest(bytes))).map_err(|e|format!("read oracle for SHA-256: {e}"))
    }).transpose()?;
    let cfg_bytes = serde_json::to_vec(&crate::config::RunConfig::from_config(config))
        .map_err(|e| format!("serialize run config: {e}"))?;
    let mut config_hasher=Sha256::new();
    config_hasher.update(&cfg_bytes);
    if let Some(sha)=&decisions_sha { config_hasher.update(sha.as_bytes()); }
    if let Some(sha)=&oracle_sha { config_hasher.update(sha.as_bytes()); }
    config_hasher.update(format!("clock={:?};quote_mode={:?};max_tape_fallback_rate_bits={:016x};startup_mono_ns={};startup_clock_approximate={};eth_price_seed_bits={:016x};schedule={}",config.clock,config.quote_mode,config.max_tape_fallback_rate.to_bits(),startup_mono_ns,approximate,eth_price_seed.unwrap_or(0.0).to_bits(),schedule_status));
    if hot_only { config_hasher.update(b"t023c_hot_only=true;background=not_run"); }
    for (tag,path) in [("watchlist",Some(&config.watchlist)),("tax_cache",config.tax_cache.as_ref()),("pair_persistence",config.pair_persistence.as_ref())] {
        config_hasher.update(tag.as_bytes());
        if let Some(path)=path {
            let bytes=std::fs::read(path).map_err(|e|format!("read config input {} for hash: {e}",path.display()))?;
            config_hasher.update(Sha256::digest(bytes));
        } else { config_hasher.update(b"absent"); }
    }
    let tape_manifest_json: Vec<_> = tape_inputs.iter().map(|(path,sha)| serde_json::json!({"path":path,"sha256":sha})).collect();
    config_hasher.update(serde_json::to_vec(&tape_manifest_json).map_err(|e|e.to_string())?);
    let config_sha = hex::encode(config_hasher.finalize());

    let mut final_states = std::io::BufWriter::new(std::fs::File::create(config.out.join("final_states.jsonl"))
        .map_err(|e| format!("create final_states: {e}"))?);
    let mut final_pairs = std::io::BufWriter::new(std::fs::File::create(config.out.join("final_pairs.jsonl"))
        .map_err(|e| format!("create final_pairs: {e}"))?);
    let mut diagnostics = std::io::BufWriter::new(std::fs::File::create(config.out.join("diagnostics.jsonl"))
        .map_err(|e| format!("create diagnostics: {e}"))?);
    let mut orders = std::io::BufWriter::new(std::fs::File::create(config.out.join("orders.jsonl"))
        .map_err(|e| format!("create orders: {e}"))?);
    let mut raw_diff = std::io::BufWriter::new(std::fs::File::create(config.out.join("raw_diff.jsonl"))
        .map_err(|e| format!("create raw_diff: {e}"))?);

    let mut corpus_reader = CorpusReader::new(open_reader(&config.corpus)?);
    let mut decision_lines = config.decisions.as_ref().map(|path| open_reader(path.as_path())).transpose()?.map(|reader|reader.lines());
    let mut oracle_reader = config.oracle.as_ref().map(|path|open_reader(path).map(OracleReader::new)).transpose()?;
    let mut pending: Vec<BufferedLog> = Vec::new();
    let mut old_block_signals: Vec<OldBlockSignal> = Vec::new();
    let mut current_block: Option<u64> = None;
    let mut current_hash: Option<[u8;32]> = None;
    let mut last_completed_ns = 0u64;
    let mut last_completed_wall = 0.0f64;
    let mut stats = CheckDecisionsStats { startup_mono_ns: Some(startup_mono_ns), startup_clock_approximate: approximate, ..Default::default() };
    let mut block_count = 0u64;
    let mut eval_durations_ns = Vec::<u128>::new();

    let flush_block = |pending: &mut Vec<BufferedLog>, old_signals: &mut Vec<OldBlockSignal>,
                       block: u64, block_hash: [u8;32], last_completed_ns: &mut u64,
                       last_completed_wall: &mut f64, pl: &mut Pipeline, stats: &mut CheckDecisionsStats,
                       final_states: &mut std::io::BufWriter<std::fs::File>,
                       final_pairs: &mut std::io::BufWriter<std::fs::File>,
                       diagnostics: &mut std::io::BufWriter<std::fs::File>,
                       orders: &mut std::io::BufWriter<std::fs::File>,
                       raw_diff: &mut std::io::BufWriter<std::fs::File>,
                       input_sha: &str, config_sha: &str, eval_durations_ns: &mut Vec<u128>| -> Result<(), String> {
        if pending.is_empty() { return Ok(()); }
        let batch_log_count=pending.len() as u64;
        let max_recv_ns = pending.iter().filter_map(|x| x.log.recv_ns).max().ok_or("offline subset has no receive clock")?;
        let max_recv_wall = pending.iter().filter_map(|x| x.log.recv_wall).filter(|x| x.is_finite()).fold(0.0f64, f64::max);
        let completed_ns = max_recv_ns.saturating_add(1).max(last_completed_ns.saturating_add(1));
        let completed_wall = (max_recv_wall + 0.000_001).max(*last_completed_wall);
        let mut buffer = BlockBatchBuffer::new(block, block_hash, 1, "offline-corpus-subset".into(), pending.len().max(1), u64::MAX);
        for entry in pending.drain(..) { buffer.push(entry).map_err(|e| format!("block {block} buffer: {e:?}"))?; }
        let batch = buffer.seal_offline(OfflineCorpusSeal { epoch: 1, input_fingerprint: input_sha.into(), completed_ns, completed_wall })
            .map_err(|e| format!("block {block} offline seal: {e:?}"))?;
        let eval_started = std::time::Instant::now();
        let (result, stage_stats) = crate::acceptance_stages::measure(||pl.evaluate_verified_batch(batch));
        let ev = result.map_err(|e| format!("block {block} evaluate: {e}"))?;
        let whole_ns=eval_started.elapsed().as_nanos();
        eval_durations_ns.push(whole_ns);
        if stage_stats.is_some() { let mut file=std::fs::OpenOptions::new().create(true).append(true).open(config.out.join("acceptance_stages.jsonl")).map_err(|e|e.to_string())?; writeln!(file,"{}",serde_json::json!({"block":block,"pipeline_whole_ns":whole_ns,"paired_stages":stage_stats,"evaluated_pairs":ev.evaluated_pairs.len()})).map_err(|e|e.to_string())?; }
        let mut pair_fp = std::collections::BTreeMap::<(String,String),String>::new();
        let traces:std::collections::BTreeMap<(String,String),&crate::pipeline::PairEvaluationTrace>=ev.pair_traces.iter().map(|trace| {
            let key=if trace.pair.0<=trace.pair.1 {(trace.pair.0.clone(),trace.pair.1.clone())} else {(trace.pair.1.clone(),trace.pair.0.clone())};
            (key,trace)
        }).collect();
        let mut trace_by_pair=std::collections::BTreeMap::<(String,String),&crate::pipeline::PairEvaluationTrace>::new();
        for (a,b) in &ev.evaluated_pairs {
            let (lo,hi) = if a.to_hex() <= b.to_hex() {(a.to_hex(),b.to_hex())} else {(b.to_hex(),a.to_hex())};
            let trace_key=if format!("{a:?}")<=format!("{b:?}") {(format!("{a:?}"),format!("{b:?}"))} else {(format!("{b:?}"),format!("{a:?}"))};
            let trace=traces.get(&trace_key).copied();
            if let Some(t)=trace { trace_by_pair.insert((lo.clone(),hi.clone()),t); }
            let fp=trace.map(|t|t.final_state_fingerprint.clone()).unwrap_or_else(||"UNKNOWN_NO_PAIR_TRACE".into());
            pair_fp.insert((lo.clone(),hi.clone()),fp.clone());
            let outcome=trace.map(|t|format!("{:?}",t.outcome)).unwrap_or_else(||"Unknown".into());
            let unknown=outcome=="Unknown";
            if unknown { stats.unknown_pair_count+=1; }
            writeln!(final_pairs,"{}",serde_json::json!({"block":block,"block_hash":hex::encode(block_hash),"pool_pair":[lo,hi],"final_state_fp":fp,"decision_coverage":if unknown{"UNKNOWN"}else{"TRACE_PRESENT"},"outcome":outcome,"gate_summary":trace.and_then(|t|t.gate_summary.clone()),"gate_reason":trace.and_then(|t|t.gate_reason.clone()),"scope":"corpus_subset_final"})).map_err(|e|e.to_string())?;
        }
        for pid in &ev.touched_pools {
            let value=pl.store.states.get(pid).and_then(|s|serde_json::to_value(s).ok()).unwrap_or(serde_json::Value::Null);
            writeln!(final_states,"{}",serde_json::json!({"block":block,"block_hash":hex::encode(block_hash),"pool":pid.to_hex(),"state":value,"scope":"corpus_subset_final"})).map_err(|e|e.to_string())?;
        }
        for sig in &ev.signals {
            let p1=sig.signal.pool_cheap.to_hex(); let p2=sig.signal.pool_expensive.to_hex();
            let (lo,hi)=if p1<=p2 {(p1,p2)} else {(p2,p1)};
            let fp=pair_fp.get(&(lo.clone(),hi.clone())).cloned();
            let val=serde_json::json!({"block":block,"block_hash":hex::encode(block_hash),"pool_pair":[lo,hi],"final_state_fp":fp,"signal":sig,"scope":"corpus_subset_final","evaluation_mode":"block-final","schedule":schedule_status});
            writeln!(diagnostics,"{}",val).map_err(|e|e.to_string())?;
            if sig.order.is_some() { writeln!(orders,"{}",val).map_err(|e|e.to_string())?; }
        }
        // Compare by unordered pool pair, retaining complete old/new JSON. The old side is a
        // sequential projection; it is never treated as a block-final oracle.
        #[derive(Clone)] struct DiffSignal { gate:String, estimate:Option<serde_json::Value>, order:Option<serde_json::Value>, raw:serde_json::Value }
        let mut old_map=std::collections::BTreeMap::<(String,String),Vec<DiffSignal>>::new();
        let mut new_map=std::collections::BTreeMap::<(String,String),Vec<DiffSignal>>::new();
        for old in old_signals.drain(..) {
            let (a,b)=if old.pool_cheap<=old.pool_expensive {(old.pool_cheap.clone(),old.pool_expensive.clone())} else {(old.pool_expensive.clone(),old.pool_cheap.clone())};
            let raw=serde_json::json!({"source":old.source,"trigger_log_index":old.log_index,"trigger_transaction_index":old.tx_index,"trigger_transaction_hash":old.tx_hash,"signal":old.raw_signal});
            old_map.entry((a,b)).or_default().push(DiffSignal{gate:old.gate_outcome,estimate:old.estimate,order:old.order,raw});
        }
        for sig in &ev.signals {
            let (a,b)=if sig.signal.pool_cheap.to_hex()<=sig.signal.pool_expensive.to_hex() {(sig.signal.pool_cheap.to_hex(),sig.signal.pool_expensive.to_hex())} else {(sig.signal.pool_expensive.to_hex(),sig.signal.pool_cheap.to_hex())};
            new_map.entry((a,b)).or_default().push(DiffSignal{gate:sig.gate_outcome.clone(),estimate:sig.estimate.clone(),order:sig.order.clone(),raw:serde_json::to_value(sig).unwrap_or_default()});
        }
        let keys:std::collections::BTreeSet<_>=old_map.keys().chain(new_map.keys()).cloned().collect();
        for key in keys {
            let old=old_map.remove(&key).unwrap_or_default(); let new=new_map.remove(&key).unwrap_or_default();
            let old_raw:Vec<_>=old.iter().map(|x|x.raw.clone()).collect(); let new_raw:Vec<_>=new.iter().map(|x|x.raw.clone()).collect();
            let old_sig:Vec<_>=old.iter().map(|x|(&x.gate,&x.estimate,&x.order)).collect(); let new_sig:Vec<_>=new.iter().map(|x|(&x.gate,&x.estimate,&x.order)).collect();
            let same=old_sig==new_sig;
            let final_trace=trace_by_pair.get(&key).copied();
            let unknown_old_only=!old.is_empty() && new.is_empty() && final_trace.is_none_or(|t|t.outcome==crate::pipeline::PairEvaluationOutcome::Unknown);
            let reason=if same {"gate_estimate_order_unchanged"} else if old.is_empty() {"new_final_signal"} else if new.is_empty() && unknown_old_only {"UNKNOWN_final_signal_trace_missing"} else if new.is_empty() {"old_signal_absent_with_pair_trace"} else if old.iter().map(|x|&x.gate).ne(new.iter().map(|x|&x.gate)) {"gate_reason_changed"} else if old.iter().map(|x|&x.order).ne(new.iter().map(|x|&x.order)) {"order_json_changed"} else {"estimate_or_signal_changed"};
            let status=if same{"stable_gate_estimate_order"}else if old.is_empty(){"new-only"}else if new.is_empty()&&unknown_old_only{"UNKNOWN"}else if new.is_empty(){"old-only"}else{"changed"};
            writeln!(raw_diff,"{}",serde_json::json!({"block":block,"block_hash":hex::encode(block_hash),"pool_pair":[key.0,key.1],"final_state_fp":pair_fp.get(&key),"status":status,"comparison_fields":["gate_outcome","estimate_json","order_json"],"reason":reason,"pair_trace":final_trace,"old_raw":old_raw,"new_raw":new_raw})).map_err(|e|e.to_string())?;
        }
        writeln!(diagnostics,"{}",serde_json::json!({"block":block,"block_hash":hex::encode(block_hash),"record":"block_completion","scope":"corpus_subset_final","corpus_sha256":input_sha,"config_sha256":config_sha,"completed_ns":completed_ns,"applied_logs":ev.applied_logs,"touched_pools":ev.touched_pools.iter().map(|x|x.to_hex()).collect::<Vec<_>>(),"evaluated_pairs":ev.evaluated_pairs.len(),"signals":ev.signals.len(),"orders":ev.signals.iter().filter(|s|s.order.is_some()).count(),"suppressed_best1":ev.suppressed_best1,"schedule":schedule_status,"canonical_completeness":"UNKNOWN"})).map_err(|e|e.to_string())?;
        stats.logs_total += batch_log_count;
        stats.logs_matched += batch_log_count;
        stats.signals_total += ev.signals.len() as u64;
        stats.signals_matched += ev.signals.len() as u64;
        stats.order_matches += ev.signals.iter().filter(|s|s.order.is_some()).count() as u64;
        *last_completed_ns=completed_ns; *last_completed_wall=completed_wall;
        Ok(())
    };

    let mut log_idx=0u64;
    loop {
        let raw=corpus_reader.next_log()?;
        let old_row=if let Some(lines)=decision_lines.as_mut() {
            match lines.next() {
                Some(line)=>{
                    let line=line.map_err(|e|e.to_string())?;
                    if line.trim().is_empty(){return Err(format!("empty decisions row {log_idx}"));}
                    Some(BlockFinalOldRow::Decisions(serde_json::from_str(&line).map_err(|e|format!("decision row {log_idx}: {e}"))?))
                }
                None=>None,
            }
        } else {
            oracle_reader.as_mut().expect("exactly one old input source").next_record()?.map(BlockFinalOldRow::Oracle)
        };
        match (raw,old_row) {
            (None,None)=>break,
            (Some(_),None)=>return Err(format!("old decision/oracle input ended before corpus at {log_idx}")),
            (None,Some(_))=>return Err(format!("old decision/oracle input contains extra row at {log_idx}")),
            (Some(raw),Some(old_row))=>{
                let log=raw.decode().map_err(|e|format!("decode log {log_idx}: {e}"))?;
                let (row_block,row_log_index,jobs,old_signals)=match old_row {
                    BlockFinalOldRow::Decisions(dec)=>{
                        let signals=dec.signals.into_iter().map(|signal|{
                            let raw_signal=serde_json::to_value(&signal).unwrap_or_default();
                            OldBlockSignal{source:"decisions".into(),log_index:log.log_index,tx_index:log.tx_index,tx_hash:hex::encode(log.tx_hash),pool_cheap:signal.pool_cheap, pool_expensive:signal.pool_expensive,gate_outcome:signal.gate_outcome,estimate:signal.estimate,order:signal.order,raw_signal}
                        }).collect::<Vec<_>>();
                        (dec.block,dec.log_index,dec.applied_jobs,signals)
                    }
                    BlockFinalOldRow::Oracle(record)=>{
                        let signals=record.signals.into_iter().map(|signal|{
                            let gate=signal.gate_outcome.clone().unwrap_or_else(||"UNKNOWN_ORACLE_GATE_MISSING".into());
                            let raw_signal=serde_json::to_value(&signal).unwrap_or_default();
                            OldBlockSignal{source:"oracle".into(),log_index:log.log_index,tx_index:log.tx_index,tx_hash:hex::encode(log.tx_hash),pool_cheap:signal.pool_cheap,pool_expensive:signal.pool_expensive,gate_outcome:gate,estimate:signal.estimate,order:signal.order,raw_signal}
                        }).collect::<Vec<_>>();
                        (record.block,record.log_index,Vec::new(),signals)
                    }
                };
                if row_block!=log.block || row_log_index!=log.log_index{return Err(format!("corpus/decision identity mismatch row {log_idx}: corpus block/log={}/{}, old block/log={}/{}",log.block,log.log_index,row_block,row_log_index));}
                let hash=raw.block_hash.as_deref().ok_or_else(||format!("missing blockHash at corpus row {log_idx}"))
                    .and_then(|s|parse_b256(s).map_err(|e|format!("bad blockHash row {log_idx}: {e}")))?;
                if current_block.is_some_and(|b|b!=log.block) {
                    flush_block(&mut pending,&mut old_block_signals,current_block.unwrap(),current_hash.unwrap(),&mut last_completed_ns,&mut last_completed_wall,&mut pl,&mut stats,&mut final_states,&mut final_pairs,&mut diagnostics,&mut orders,&mut raw_diff,&input_sha,&config_sha,&mut eval_durations_ns)?;
                    block_count+=1;
                }
                if current_block.is_none() || current_block!=Some(log.block) {current_block=Some(log.block);current_hash=Some(hash);}
                if current_hash!=Some(hash){return Err(format!("multiple block hashes at height {}",log.block));}
                old_block_signals.extend(old_signals);
                pending.push(BufferedLog{log,block_hash:hash,epoch:1,applied_jobs:jobs});
                log_idx+=1;
            }
        }
    }
    if let Some(block)=current_block {
        flush_block(&mut pending,&mut old_block_signals,block,current_hash.unwrap(),&mut last_completed_ns,&mut last_completed_wall,&mut pl,&mut stats,&mut final_states,&mut final_pairs,&mut diagnostics,&mut orders,&mut raw_diff,&input_sha,&config_sha,&mut eval_durations_ns)?;
        block_count+=1;
    }
    for writer in [&mut final_states,&mut final_pairs,&mut diagnostics,&mut orders,&mut raw_diff] {writer.flush().map_err(|e|e.to_string())?;}
    pl.finalize_stats();
    stats.tape_miss_count=pl.tape_miss_count();
    let (fallbacks,lookups)=pl.tape_fallback_stats();
    stats.tape_fallback_count=fallbacks; stats.tape_fallback_rate=if lookups>0 {fallbacks as f64/lookups as f64}else{0.0};
    let tape_has_ids=pl.tape_has_ids();
    let fallback_violation=stats.tape_fallback_rate>config.max_tape_fallback_rate || (lookups>0 && !tape_has_ids);
    let degenerate=stats.order_matches==0;
    let fallback_status=if lookups==0{"NO_LOOKUPS"}else if !tape_has_ids{"UNKNOWN_IDLESS_TAPE"}else if fallback_violation{"FAIL"}else{"PASS"};
    let orders_status=if schedule_status!="conditional_recorded_jobs"{"INCOMPLETE_UNKNOWN_SCHEDULE_NO_RECORDED_APPLIED_JOBS"}else if degenerate{"DEGENERATE"}else{"OBSERVED"};
    let mut sorted_eval_ns=eval_durations_ns.clone(); sorted_eval_ns.sort_unstable();
    let percentile=|p:usize| -> Option<u128> { if sorted_eval_ns.is_empty(){None}else{Some(sorted_eval_ns[((sorted_eval_ns.len()-1)*p/100).min(sorted_eval_ns.len()-1)])} };
    let performance=serde_json::json!({"measurement":"time spent inside Pipeline::evaluate_verified_batch only; excludes tape load, block buffering, rawdiff/artifact IO","unit":"nanoseconds","batches":sorted_eval_ns.len(),"total_ns":sorted_eval_ns.iter().sum::<u128>(),"p50_ns":percentile(50),"p99_ns":percentile(99),"max_ns":sorted_eval_ns.last(),"min_ns":sorted_eval_ns.first()});
    std::fs::write(config.out.join("performance.json"),serde_json::to_vec_pretty(&performance).map_err(|e|e.to_string())?).map_err(|e|format!("write performance: {e}"))?;
    let summary=serde_json::json!({"evaluation_mode":"block-final","completion_scope":"corpus_subset_final","canonical_completeness":"UNKNOWN","window_query_coverage":"UNKNOWN: pair trace covers final state fingerprint and evaluation trace, but not RPC/window query completeness","schedule":schedule_status,"corpus_sha256":input_sha,"decisions_sha256":decisions_sha,"oracle_sha256":oracle_sha,"config_sha256":config_sha,"tape_inputs":tape_manifest_json,"blocks":block_count,"logs":log_idx,"signals":stats.signals_total,"pair_trace_unknown_count":stats.unknown_pair_count,"orders":stats.order_matches,"orders_status":orders_status,"financial_status":if stats.order_matches==0{"DEGENERATE_NO_ORDER_PNL_INFERENCE"}else{"NOT_A_FILL_RECORD"},"tape_misses":stats.tape_miss_count,"tape_lookups":lookups,"tape_lookup_status":if lookups==0{"NO_LOOKUPS"}else{"OBSERVED"},"tape_has_ids":tape_has_ids,"tape_identity_status":if tape_has_ids{"ID_MATCHING_AVAILABLE"}else{"IDLESS_UNVERIFIED"},"tape_fallbacks":fallbacks,"tape_fallback_rate":stats.tape_fallback_rate,"tape_fallback_threshold":config.max_tape_fallback_rate,"tape_fallback_status":fallback_status,"startup_mono_ns":startup_mono_ns,"startup_clock_approximate":approximate,"effective_eth_price_seed_bits":format!("{:016x}",eth_price_seed.unwrap_or(0.0).to_bits()),"orders_per_log":format!("{:?}",config.orders_per_log),"best1_scope":if config.orders_per_log==crate::config::OrdersPerLog::Best1{"one winner per closed block batch"}else{"all candidates per closed block batch"}});
    std::fs::write(config.out.join("summary.json"),serde_json::to_vec_pretty(&summary).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
    if stats.tape_miss_count>0 {return Err(format!("block-final strict miss: {} tape misses; artifacts retained at {}",stats.tape_miss_count,config.out.display()));}
    if fallback_violation {return Err(format!("block-final strict fallback validation failed: id_bearing={} rate={:.6} ({} / {}) threshold={:.6}; artifacts retained at {}",tape_has_ids,stats.tape_fallback_rate,fallbacks,lookups,config.max_tape_fallback_rate,config.out.display()));}
    eprintln!("[BlockFinalOffline] {}",summary);
    Ok(stats)
}

fn resolve_startup_mono_ns(
    exact: Option<u64>,
    created_utc_epoch: Option<f64>,
    first_recv: Option<(u64, f64)>,
) -> Result<(u64, bool), String> {
    if let Some(t) = exact {
        return Ok((t, false));
    }
    if let (Some(created), Some((recv_ns, recv_wall))) = (created_utc_epoch, first_recv) {
        let estimated = recv_ns as f64 - (recv_wall - created) * 1e9;
        if estimated.is_finite() && estimated > 0.0 && estimated <= u64::MAX as f64 {
            return Ok((estimated as u64, true));
        }
    }
    Err("[CheckDeterminism] startup_mono_ns is missing and cannot be estimated: corpus needs created_utc and a first log with receive time".to_string())
}

/// Mirror TapeRpc's numbered gzip shard discovery while binding every consumed shard into
/// the replay identity. A higher-numbered file after a gap means the loader would silently
/// stop early, so block-final refuses that ambiguous tape.
fn tape_input_manifest(tape: Option<&std::path::Path>) -> Result<Vec<(String, String)>, String> {
    let Some(path) = tape else { return Ok(Vec::new()); };
    let mut paths = Vec::new();
    if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
        if let Some(stem) = name.strip_suffix(".0.jsonl.gz") {
            let dir = path.parent().unwrap_or_else(|| std::path::Path::new("."));
            let prefix = format!("{stem}.");
            let mut max_index = None;
            for entry in std::fs::read_dir(dir).map_err(|e| format!("read tape directory {}: {e}", dir.display()))? {
                let entry = entry.map_err(|e| e.to_string())?;
                let Some(part_name) = entry.file_name().to_str().map(str::to_owned) else { continue; };
                if let Some(index) = part_name.strip_prefix(&prefix).and_then(|s| s.strip_suffix(".jsonl.gz"))
                    .and_then(|s| s.parse::<u32>().ok()) {
                    max_index = Some(max_index.map_or(index, |old: u32| old.max(index)));
                }
            }
            let mut i = 0u32;
            loop {
                let part = dir.join(format!("{stem}.{i}.jsonl.gz"));
                if !part.exists() {
                    if max_index.is_some_and(|max| max >= i) { return Err(format!("tape shard gap at {}", part.display())); }
                    break;
                }
                paths.push(part);
                i = i.checked_add(1).ok_or("tape shard index overflow")?;
            }
            if paths.is_empty() { return Err(format!("no tape shards found for {}", path.display())); }
        } else {
            paths.push(path.to_path_buf());
        }
    } else { paths.push(path.to_path_buf()); }
    paths.into_iter().map(|p| {
        let bytes = std::fs::read(&p).map_err(|e| format!("read tape input {} for SHA-256: {e}", p.display()))?;
        Ok((p.display().to_string(), hex::encode(Sha256::digest(bytes))))
    }).collect()
}

#[cfg(test)]
mod tape_input_manifest_tests {
    use super::tape_input_manifest;
    use std::io::Write;

    #[test]
    fn rotated_tape_manifest_hashes_every_contiguous_shard() {
        let dir = tempfile::tempdir().unwrap();
        let base = dir.path().join("tape.0.jsonl.gz");
        for (name, bytes) in [("tape.0.jsonl.gz", b"shard0".as_slice()), ("tape.1.jsonl.gz", b"shard1".as_slice())] {
            std::fs::File::create(dir.path().join(name)).unwrap().write_all(bytes).unwrap();
        }
        let manifest = tape_input_manifest(Some(&base)).unwrap();
        assert_eq!(manifest.len(), 2);
        assert!(manifest[0].0.ends_with("tape.0.jsonl.gz"));
        assert!(manifest[1].0.ends_with("tape.1.jsonl.gz"));
        assert_ne!(manifest[0].1, manifest[1].1);
    }

    #[test]
    fn rotated_tape_manifest_rejects_missing_shard_before_later_part() {
        let dir = tempfile::tempdir().unwrap();
        let base = dir.path().join("tape.0.jsonl.gz");
        std::fs::write(&base, b"shard0").unwrap();
        std::fs::write(dir.path().join("tape.2.jsonl.gz"), b"shard2").unwrap();
        let error = tape_input_manifest(Some(&base)).unwrap_err();
        assert!(error.contains("tape shard gap"));
    }
}

#[cfg(test)]
mod startup_clock_resolution_tests {
    use super::resolve_startup_mono_ns;

    #[test]
    fn missing_unestimable_startup_clock_is_an_error() {
        let error = resolve_startup_mono_ns(None, None, None).unwrap_err();
        assert!(error.contains("startup_mono_ns is missing and cannot be estimated"));
    }

    #[test]
    fn estimated_startup_clock_is_marked_approximate() {
        let (clock, approximate) = resolve_startup_mono_ns(
            None,
            Some(100.0),
            Some((5_000_000_000, 104.0)),
        )
        .unwrap();
        assert_eq!(clock, 1_000_000_000);
        assert!(approximate);
    }

    #[test]
    fn recorded_startup_clock_is_exact() {
        assert_eq!(resolve_startup_mono_ns(Some(17), None, None), Ok((17, false)));
    }
}
