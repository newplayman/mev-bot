//! Synthetic burst fixture benchmark measuring where hot-thread time goes
//! when one log yields >= 30 order-eligible pair signals.

use rh_core::amm_state::V2_SYNC_TOPIC;
use rh_core::types::format_address;
use rh_engine::corpus_writer::CorpusWriter;
use rh_engine::shadow_instr::{handle_node_log, LatHists, ShadowInstr};
use rh_engine::timing::SanityParams;
use rh_hotpath::event::NodeFullLog;
use rh_replay::clock::ClockMode;
use rh_replay::config::Config;
use rh_replay::pipeline::Pipeline;
use rh_replay::types::{
    ExportedPairItem, ExportedPool, ExportedWatchlist, PairPersistenceTable, RawLog,
    RuntimeWatchlist, TaxCache, USDC_ADDRESS, WETH_ADDRESS,
};
use ruint::aliases::U256;
use std::collections::HashMap;
use std::fs::File;
use std::time::Instant;

fn make_address(prefix: u8, idx: u8) -> [u8; 20] {
    let mut addr = [0u8; 20];
    addr[0] = prefix;
    addr[19] = idx;
    addr
}

fn u256_to_be_bytes(v: U256) -> [u8; 32] {
    v.to_be_bytes()
}

fn sync_log_data(r0: U256, r1: U256) -> Vec<u8> {
    let mut data = Vec::with_capacity(64);
    data.extend_from_slice(&u256_to_be_bytes(r0));
    data.extend_from_slice(&u256_to_be_bytes(r1));
    data
}

fn create_burst_fixture(num_candidates: usize) -> (RuntimeWatchlist, [u8; 20], Vec<[u8; 20]>) {
    let weth_hex = format_address(&WETH_ADDRESS);
    let usdc_hex = format_address(&USDC_ADDRESS);

    let trigger_pool = make_address(0x10, 0);
    let trigger_hex = format_address(&trigger_pool);

    let mut candidate_pools = Vec::new();
    let mut all_pool_hexes = Vec::new();
    all_pool_hexes.push(trigger_hex.clone());

    let mut pools = HashMap::new();

    pools.insert(
        trigger_hex.clone(),
        ExportedPool {
            pool: trigger_hex.clone(),
            token0: Some(weth_hex.clone()),
            token1: Some(usdc_hex.clone()),
            fee: None,
            is_v3: false,
            is_v4: false,
            tick_spacing: None,
            hooks: None,
            usd_volume: Some(100_000.0),
            usd_volume_hex: None,
            factory: Some("0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f".to_string()),
            fee_bps: 30.0,
            fee_bps_hex: None,
            fee_ok: true,
            fee_status: None,
            venue: Some("uniswap_v2".to_string()),
        },
    );

    for i in 1..=num_candidates {
        let pool = make_address(0x20, i as u8);
        let pool_hex = format_address(&pool);
        candidate_pools.push(pool);
        all_pool_hexes.push(pool_hex.clone());

        pools.insert(
            pool_hex.clone(),
            ExportedPool {
                pool: pool_hex,
                token0: Some(weth_hex.clone()),
                token1: Some(usdc_hex.clone()),
                fee: None,
                is_v3: false,
                is_v4: false,
                tick_spacing: None,
                hooks: None,
                usd_volume: Some(100_000.0),
                usd_volume_hex: None,
                factory: Some("0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f".to_string()),
                fee_bps: 30.0,
                fee_bps_hex: None,
                fee_ok: true,
                fee_status: None,
                venue: Some("uniswap_v2".to_string()),
            },
        );
    }

    let exported = ExportedWatchlist {
        v3_onchain_fee_venues: Vec::new(),
        pools,
        pair_index: vec![ExportedPairItem {
            pair: (weth_hex, usdc_hex),
            pools: all_pool_hexes,
        }],
    };

    let wl = RuntimeWatchlist::from_exported(exported).expect("valid watchlist");
    (wl, trigger_pool, candidate_pools)
}

#[test]
fn test_measure_burst_hot_thread_breakdown() {
    const NUM_CANDIDATES: usize = 34; // 34 candidates >= 30
    let (wl, trigger_pool, candidates) = create_burst_fixture(NUM_CANDIDATES);

    let tmp = tempfile::tempdir().unwrap();
    let cfg = Config {
        out: tmp.path().to_path_buf(),
        clock: ClockMode::Live,
        min_net_profit_usd: 0.03,
        min_effective_excess_bps: 3.0,
        ..Default::default()
    };

    let mut pl = Pipeline::new(
        &cfg,
        &wl,
        None,
        TaxCache::default(),
        PairPersistenceTable::default(),
        Some(2500.0), // ETH price USD seed
    );

    // Initial reserves:
    // Candidates have reserve0 = 100 ETH (100 * 1e18), reserve1 = 200_000 USDC (200_000 * 1e6) -> price 2000.0
    // Trigger pool initially 2000.0
    let eth_unit = U256::from(10).pow(U256::from(18));
    let usdc_unit = U256::from(10).pow(U256::from(6));
    let r0_seed = U256::from(100) * eth_unit;
    let r1_seed = U256::from(200_000) * usdc_unit;

    // Seed candidate states using synthetic Sync logs
    for (i, pool) in candidates.iter().enumerate() {
        let raw = RawLog {
            block_hash: None,
            address: Some(format_address(pool)),
            topics: vec![format!("0x{}", hex::encode(V2_SYNC_TOPIC))],
            data: Some(format!("0x{}", hex::encode(sync_log_data(r0_seed, r1_seed)))),
            block_number: Some(serde_json::json!(100)),
            log_index: Some(serde_json::json!(i as u64 + 1)),
            transaction_index: Some(serde_json::json!(0)),
            transaction_hash: Some(format!("0x{:064x}", i + 1)),
            removed: Some(false),
            recv_ns: None,
            recv_wall: None,
            recv_wall_bits: None,
        };
        let decoded = raw.decode().unwrap();
        pl.handle_log(&decoded);
    }

    // Now construct the BURST LOG on trigger pool:
    // Trigger pool price changes to 3000.0: reserve0 = 100 ETH, reserve1 = 300_000 USDC
    let r0_burst = U256::from(100) * eth_unit;
    let r1_burst = U256::from(300_000) * usdc_unit;
    let burst_data = sync_log_data(r0_burst, r1_burst);

    let t_now = rh_hotpath::clock::mono_ns();
    let burst_node_log = NodeFullLog {
        recv_wall_bits: None,
        recv_ns: t_now,
        parsed_ns: t_now + 1000,
        block: 101,
        tx_hash: [0x55u8; 32],
        tx_index: 0,
        log_index: 1,
        address: trigger_pool,
        topic0: V2_SYNC_TOPIC,
        removed: false,
        data_len: burst_data.len(),
        topics: vec![V2_SYNC_TOPIC],
        data: burst_data,
        block_hash: None,
    };

    let dec_path = tmp.path().join("decisions.jsonl");
    let mut dec_w = std::io::BufWriter::new(File::create(&dec_path).unwrap());
    let mut corpus = CorpusWriter::new_with_writer(Vec::<u8>::new(), None).unwrap();
    let mut timing_buf = Vec::<u8>::new();
    let mut instr = ShadowInstr::new(
        &mut timing_buf,
        false,
        0,
        SanityParams {
            max_gross_over_notional: 0.05,
            min_swaps_per_pool: 1,
        },
    );
    let mut lat = LatHists::new();


    let t_start = Instant::now();
    handle_node_log(
        &mut pl,
        &mut corpus,
        &mut dec_w,
        &mut instr,
        &mut lat,
        &burst_node_log,
        t_now + 2000,
    )
    .unwrap();
    let total_elapsed_us = t_start.elapsed().as_micros() as u64;

    use std::io::Write;
    dec_w.flush().unwrap();

    let orders_emitted = pl.scheduler_stats.local2_orders_emitted;
    assert!(
        orders_emitted >= 30,
        "Fixture must yield >= 30 orders, got {}",
        orders_emitted
    );

    let j = instr.to_json(orders_emitted, None);
    let breakdown = &j["gate_breakdown_us"];

    // Parse timing_buf to get exact per-phase totals across all signals in this burst log
    let timing_str = String::from_utf8(timing_buf).unwrap();
    let mut sum_judge_us = 0u64;
    let mut sum_window_us = 0u64;
    let mut sum_prescreen_us = 0u64;
    let mut sum_post_build_us = 0u64;
    let mut count_signals = 0usize;

    for line in timing_str.lines() {
        if line.trim().is_empty() {
            continue;
        }
        let v: serde_json::Value = serde_json::from_str(line).unwrap();
        let ph = &v["phases"];
        if let Some(x) = ph["judge_pre_gates_us"].as_u64() {
            sum_judge_us += x;
        }
        if let Some(x) = ph["window_lookup_us"].as_u64() {
            sum_window_us += x;
        }
        if let Some(x) = ph["prescreen_us"].as_u64() {
            sum_prescreen_us += x;
        }
        if let Some(x) = ph["post_gates_build_us"].as_u64() {
            sum_post_build_us += x;
        }
        count_signals += 1;
    }

    let pipeline_signals_sum_us = sum_judge_us + sum_window_us + sum_prescreen_us + sum_post_build_us;
    let outside_pipeline_us = total_elapsed_us.saturating_sub(pipeline_signals_sum_us);

    println!("============================================================");
    println!("=== STEP 1: BURST HOT-THREAD TIME BREAKDOWN (34 SIGNALS) ===");
    println!("============================================================");
    println!("Signals count in burst log: {}", count_signals);
    println!("Total handle_node_log wall time: {} us", total_elapsed_us);
    println!();
    println!("--- Per-Phase Totals across all signals ---");
    println!("  1. judge_and_pre_gates:          {:6} us ({:5.1}%)", sum_judge_us, (sum_judge_us as f64 / total_elapsed_us as f64) * 100.0);
    println!("  2. window_lookup:                {:6} us ({:5.1}%)", sum_window_us, (sum_window_us as f64 / total_elapsed_us as f64) * 100.0);
    println!("  3. local_prescreen_estimate:     {:6} us ({:5.1}%)", sum_prescreen_us, (sum_prescreen_us as f64 / total_elapsed_us as f64) * 100.0);
    println!("  4. post_gates_and_order_build:   {:6} us ({:5.1}%)", sum_post_build_us, (sum_post_build_us as f64 / total_elapsed_us as f64) * 100.0);
    println!("  Subtotal inside signal loop:     {:6} us ({:5.1}%)", pipeline_signals_sum_us, (pipeline_signals_sum_us as f64 / total_elapsed_us as f64) * 100.0);
    println!("  Outside signal loop (decisions   {:6} us ({:5.1}%)", outside_pipeline_us, (outside_pipeline_us as f64 / total_elapsed_us as f64) * 100.0);
    println!("    serialization & write, instr):");
    println!();
    println!("--- Per-Signal Histogram Metrics ---");
    println!(
        "  judge_and_pre_gates:          p50={}us, p99={}us, max={}us",
        breakdown["judge_and_pre_gates"]["p50_us"],
        breakdown["judge_and_pre_gates"]["p99_us"],
        breakdown["judge_and_pre_gates"]["max_us"]
    );
    println!(
        "  window_lookup:                p50={}us, p99={}us, max={}us",
        breakdown["window_lookup_state_snapshot_dedup_fp"]["p50_us"],
        breakdown["window_lookup_state_snapshot_dedup_fp"]["p99_us"],
        breakdown["window_lookup_state_snapshot_dedup_fp"]["max_us"]
    );
    println!(
        "  local_prescreen_estimate:     p50={}us, p99={}us, max={}us",
        breakdown["local_prescreen_estimate"]["p50_us"],
        breakdown["local_prescreen_estimate"]["p99_us"],
        breakdown["local_prescreen_estimate"]["max_us"]
    );
    println!(
        "  post_gates_and_order_build:   p50={}us, p99={}us, max={}us",
        breakdown["post_gates_and_order_build"]["p50_us"],
        breakdown["post_gates_and_order_build"]["p99_us"],
        breakdown["post_gates_and_order_build"]["max_us"]
    );
    println!();
    println!(
        "--- End-to-End Latency recv->order ---");
    println!(
        "  p50={}us, p90={}us, p99={}us, max={}us",
        lat.recv_to_order.value_at_quantile(0.50),
        lat.recv_to_order.value_at_quantile(0.90),
        lat.recv_to_order.value_at_quantile(0.99),
        lat.recv_to_order.max()
    );
    println!("============================================================");
}

#[test]
fn test_finer_split_microbenchmark() {
    const NUM_CANDIDATES: usize = 34;
    let (wl, trigger_pool, candidates) = create_burst_fixture(NUM_CANDIDATES);
    let tmp = tempfile::tempdir().unwrap();
    let cfg = Config {
        out: tmp.path().to_path_buf(),
        clock: ClockMode::Live,
        min_net_profit_usd: 0.03,
        min_effective_excess_bps: 3.0,
        ..Default::default()
    };
    let mut pl = Pipeline::new(
        &cfg,
        &wl,
        None,
        TaxCache::default(),
        PairPersistenceTable::default(),
        Some(2500.0),
    );

    let eth_unit = U256::from(10).pow(U256::from(18));
    let usdc_unit = U256::from(10).pow(U256::from(6));
    let r0_seed = U256::from(100) * eth_unit;
    let r1_seed = U256::from(200_000) * usdc_unit;

    for (i, pool) in candidates.iter().enumerate() {
        let raw = RawLog {
            block_hash: None,
            address: Some(format_address(pool)),
            topics: vec![format!("0x{}", hex::encode(V2_SYNC_TOPIC))],
            data: Some(format!("0x{}", hex::encode(sync_log_data(r0_seed, r1_seed)))),
            block_number: Some(serde_json::json!(100)),
            log_index: Some(serde_json::json!(i as u64 + 1)),
            transaction_index: Some(serde_json::json!(0)),
            transaction_hash: Some(format!("0x{:064x}", i + 1)),
            removed: Some(false),
            recv_ns: None,
            recv_wall: None,
            recv_wall_bits: None,
        };
        let decoded = raw.decode().unwrap();
        pl.handle_log(&decoded);
    }

    let r0_burst = U256::from(100) * eth_unit;
    let r1_burst = U256::from(300_000) * usdc_unit;
    let burst_data = sync_log_data(r0_burst, r1_burst);
    let raw = RawLog {
        block_hash: None,
        address: Some(format_address(&trigger_pool)),
        topics: vec![format!("0x{}", hex::encode(V2_SYNC_TOPIC))],
        data: Some(format!("0x{}", hex::encode(burst_data))),
        block_number: Some(serde_json::json!(101)),
        log_index: Some(serde_json::json!(1)),
        transaction_index: Some(serde_json::json!(0)),
        transaction_hash: Some("0x5555555555555555555555555555555555555555555555555555555555555555".to_string()),
        removed: Some(false),
        recv_ns: None,
        recv_wall: None,
        recv_wall_bits: None,
    };
    let dl = raw.decode().unwrap();
    pl.handle_log(&dl);

    // Now isolate components for candidate 0:
    let pool_a = trigger_pool;
    let pool_b = candidates[0];
    let pool_a_id = rh_replay::types::PoolId::Address(pool_a);
    let pool_b_id = rh_replay::types::PoolId::Address(pool_b);
    let state_a = pl.store.states.get(&pool_a_id).unwrap().clone();
    let state_b = pl.store.states.get(&pool_b_id).unwrap().clone();
    let prop_a = &pl.wl.pool_props[&pool_a_id];
    let prop_b = &pl.wl.pool_props[&pool_b_id];
    let _meta_a = &pl.wl.pool_meta[&pool_a_id];
    let _meta_b = &pl.wl.pool_meta[&pool_b_id];

    // Measure judge_pair:
    let iters = 10_000;
    let t0 = Instant::now();
    let mut sig_opt = None;
    for _ in 0..iters {
        sig_opt = rh_core::detect::judge_pair(
            &state_a, &state_b, prop_a.fee_bps, prop_b.fee_bps,
            prop_a.usd_volume.unwrap_or(0.0), prop_b.usd_volume.unwrap_or(0.0),
            rh_core::detect::MAX_EXCESS_BPS_DEFAULT, 1000.0,
        );
    }
    let judge_ns_per_call = t0.elapsed().as_nanos() as f64 / iters as f64;
    let sig = sig_opt.unwrap();

    let meta_c = &pl.wl.pool_meta[&sig.pool_cheap];
    let meta_e = &pl.wl.pool_meta[&sig.pool_expensive];
    let q_meta_c = rh_replay::replay::to_quote_meta(sig.pool_cheap, meta_c);
    let q_meta_e = rh_replay::replay::to_quote_meta(sig.pool_expensive, meta_e);
    let quote_windows = HashMap::new();

    // Measure local_prescreen_estimate:
    let t0 = Instant::now();
    let mut est_res = None;
    for _ in 0..iters {
        est_res = Some(rh_quote::prescreen::local_prescreen_estimate(
            &sig, &q_meta_c, &q_meta_e, &pl.store.states, &quote_windows,
            pl.market.eth_price_usd, Some(&pl.flashloan_caps), Some(&pl.v2_fee_table),
            None, pl.market.base_fee_wei, Some(rh_replay::pipeline::MEDIAN_GAS_USED),
            0.03, false, None, false, &pl.clock,
        ));
    }
    let prescreen_ns_per_call = t0.elapsed().as_nanos() as f64 / iters as f64;
    let res = est_res.unwrap();
    let quote = res.best_quote.as_ref().unwrap();

    // Measure build_shadow_order:
    let snap_c = pl.store.states.get(&sig.pool_cheap).unwrap().clone();
    let snap_e = pl.store.states.get(&sig.pool_expensive).unwrap().clone();
    let eff_hurdle = 0.6;
    let eff_excess = 48.0;
    let t0 = Instant::now();
    let mut shadow_order_opt = None;
    for _ in 0..iters {
        shadow_order_opt = Some(rh_replay::replay::build_shadow_order(
            &sig, meta_c, meta_e, &res, quote, &pl.market, &rh_quote::CachedTaxStatus::unknown(),
            pl.now_wall, 101, 1, eff_hurdle, eff_excess, &pl.lss, &snap_c, &snap_e,
            pl.wl, &pl.v2_fee_table, rh_replay::replay::OrderBuildInputs {
                state_block_cheap: sig.block_number,
                state_block_expensive: sig.block_number,
                fee_bps_cheap_int: 30,
                fee_bps_expensive_int: 30,
                warmup: false,
            },
        ));
    }
    let order_build_ns_per_call = t0.elapsed().as_nanos() as f64 / iters as f64;
    let shadow_order = shadow_order_opt.unwrap();

    // Measure serialize_estimate_result:
    let t0 = Instant::now();
    let mut est_val_opt = None;
    for _ in 0..iters {
        est_val_opt = Some(rh_replay::types::serialize_estimate_result(Some(&res), Some(&shadow_order)));
    }
    let serialize_estimate_ns = t0.elapsed().as_nanos() as f64 / iters as f64;
    let _est_val = est_val_opt.unwrap();

    // Measure shadow_order.to_json_value():
    let t0 = Instant::now();
    let mut order_val_opt = None;
    for _ in 0..iters {
        order_val_opt = Some(shadow_order.to_json_value());
    }
    let to_json_val_ns = t0.elapsed().as_nanos() as f64 / iters as f64;
    let order_val = order_val_opt.unwrap();

    // Measure serialization of 1 order vs 34 orders in DecisionLogJson:
    use rh_engine::shadow_instr::{DecisionLogJson, DecisionSignalJson};
    let sig_1 = vec![DecisionSignalJson {
        pool_cheap: sig.pool_cheap.to_hex(),
        pool_expensive: sig.pool_expensive.to_hex(),
        gate_outcome: "order".to_string(),
        estimate: Some(_est_val.clone()),
        order: Some(order_val.clone()),
    }];
    let dec_1 = DecisionLogJson {
        block: 101,
        log_index: 1,
        recv_ns: 1000,
        applied: true,
        skip_reason: None,
        signals: sig_1,
        applied_jobs: Vec::new(),
    };

    let sig_34: Vec<_> = (0..34).map(|_| DecisionSignalJson {
        pool_cheap: sig.pool_cheap.to_hex(),
        pool_expensive: sig.pool_expensive.to_hex(),
        gate_outcome: "order".to_string(),
        estimate: Some(_est_val.clone()),
        order: Some(order_val.clone()),
    }).collect();
    let dec_34 = DecisionLogJson {
        block: 101,
        log_index: 1,
        recv_ns: 1000,
        applied: true,
        skip_reason: None,
        signals: sig_34,
        applied_jobs: Vec::new(),
    };

    let t0 = Instant::now();
    for _ in 0..iters {
        let _ = serde_json::to_string(&dec_1).unwrap();
    }
    let serde_1_order_ns = t0.elapsed().as_nanos() as f64 / iters as f64;

    let t0 = Instant::now();
    for _ in 0..iters {
        let _ = serde_json::to_string(&dec_34).unwrap();
    }
    let serde_34_orders_ns = t0.elapsed().as_nanos() as f64 / iters as f64;

    println!("=== FINER SPLIT MICROBENCHMARK (PER-SIGNAL & SERIALIZATION) ===");
    println!("  judge_pair:                    {:8.2} ns ({:5.2} us)", judge_ns_per_call, judge_ns_per_call / 1000.0);
    println!("  local_prescreen_estimate:      {:8.2} ns ({:5.2} us)", prescreen_ns_per_call, prescreen_ns_per_call / 1000.0);
    println!("  build_shadow_order:            {:8.2} ns ({:5.2} us)", order_build_ns_per_call, order_build_ns_per_call / 1000.0);
    println!("  serialize_estimate_result:     {:8.2} ns ({:5.2} us)", serialize_estimate_ns, serialize_estimate_ns / 1000.0);
    println!("  shadow_order.to_json_value():  {:8.2} ns ({:5.2} us)", to_json_val_ns, to_json_val_ns / 1000.0);
    let post_gates_build_sum_ns = order_build_ns_per_call + serialize_estimate_ns + to_json_val_ns;
    println!("  Total order build + serde:     {:8.2} ns ({:5.2} us)", post_gates_build_sum_ns, post_gates_build_sum_ns / 1000.0);
    println!();
    println!("  DecisionLogJson serialization (1 order):   {:8.2} ns ({:5.2} us)", serde_1_order_ns, serde_1_order_ns / 1000.0);
    println!("  DecisionLogJson serialization (34 orders):  {:8.2} ns ({:5.2} us)", serde_34_orders_ns, serde_34_orders_ns / 1000.0);
    println!("===============================================================");
}

#[test]
fn test_best1_vs_all_latency_and_subset() {
    const NUM_CANDIDATES: usize = 34;
    let (wl, trigger_pool, candidates) = create_burst_fixture(NUM_CANDIDATES);

    let eth_unit = U256::from(10).pow(U256::from(18));
    let usdc_unit = U256::from(10).pow(U256::from(6));
    let r0_seed = U256::from(100) * eth_unit;
    let r1_seed = U256::from(200_000) * usdc_unit;

    let tmp = tempfile::tempdir().unwrap();
    let out_dir_all = tmp.path().join("out_all");
    let out_dir_best1 = tmp.path().join("out_best1");
    std::fs::create_dir_all(&out_dir_all).unwrap();
    std::fs::create_dir_all(&out_dir_best1).unwrap();

    let all_decisions_path = out_dir_all.join("decisions.jsonl");
    let best1_decisions_path = out_dir_best1.join("decisions.jsonl");

    // Use one synthetic quote-wall snapshot for both runs so equality measures the
    // algorithm/output subset, not a live-clock second boundary changing deadline.
    // Instant below still measures actual elapsed runtime for the latency comparison.
    // 1. Run ALL mode
    let cfg_all = Config {
        out: out_dir_all.clone(),
        clock: ClockMode::Synthetic,
        min_net_profit_usd: 0.03,
        min_effective_excess_bps: 3.0,
        orders_per_log: rh_replay::config::OrdersPerLog::All,
        ..Default::default()
    };
    let mut pl_all = Pipeline::new(
        &cfg_all,
        &wl,
        None,
        TaxCache::default(),
        PairPersistenceTable::default(),
        Some(2500.0),
    );

    // Warmup candidates using RawLog
    for (i, pool) in candidates.iter().enumerate() {
        let raw = RawLog {
            block_hash: None,
            address: Some(format_address(pool)),
            topics: vec![format!("0x{}", hex::encode(V2_SYNC_TOPIC))],
            data: Some(format!("0x{}", hex::encode(sync_log_data(r0_seed, r1_seed)))),
            block_number: Some(serde_json::json!(100)),
            log_index: Some(serde_json::json!(i as u64 + 1)),
            transaction_index: Some(serde_json::json!(0)),
            transaction_hash: Some(format!("0x{:064x}", i + 1)),
            removed: Some(false),
            recv_ns: None,
            recv_wall: None,
            recv_wall_bits: None,
        };
        let decoded = raw.decode().unwrap();
        pl_all.handle_log(&decoded);
    }

    let mut dec_w_all = std::io::BufWriter::new(File::create(&all_decisions_path).unwrap());
    let mut corpus_all = CorpusWriter::new_with_writer(Vec::<u8>::new(), None).unwrap();
    let mut timing_buf_all = Vec::<u8>::new();
    let mut instr_all = ShadowInstr::new(
        &mut timing_buf_all,
        false,
        0,
        SanityParams {
            max_gross_over_notional: 0.05,
            min_swaps_per_pool: 1,
        },
    );
    let mut lat_all = LatHists::new();

    // Trigger burst log
    let r0_burst = U256::from(100) * eth_unit;
    let r1_burst = U256::from(300_000) * usdc_unit;
    let burst_data = sync_log_data(r0_burst, r1_burst);
    let t_now = rh_hotpath::clock::mono_ns();
    let burst_node_log = NodeFullLog {
        recv_wall_bits: None,
        recv_ns: t_now,
        parsed_ns: t_now + 1000,
        block: 101,
        tx_hash: [0x55u8; 32],
        tx_index: 0,
        log_index: 1,
        address: trigger_pool,
        topic0: V2_SYNC_TOPIC,
        removed: false,
        data_len: burst_data.len(),
        topics: vec![V2_SYNC_TOPIC],
        data: burst_data.clone(),
        block_hash: None,
    };

    let t0 = Instant::now();
    handle_node_log(
        &mut pl_all,
        &mut corpus_all,
        &mut dec_w_all,
        &mut instr_all,
        &mut lat_all,
        &burst_node_log,
        t_now + 2000,
    ).unwrap();
    let elapsed_all = t0.elapsed();
    use std::io::Write;
    dec_w_all.flush().unwrap();
    drop(dec_w_all);

    // 2. Run BEST1 mode
    let cfg_best1 = Config {
        out: out_dir_best1.clone(),
        clock: ClockMode::Synthetic,
        min_net_profit_usd: 0.03,
        min_effective_excess_bps: 3.0,
        orders_per_log: rh_replay::config::OrdersPerLog::Best1,
        ..Default::default()
    };
    let mut pl_best1 = Pipeline::new(
        &cfg_best1,
        &wl,
        None,
        TaxCache::default(),
        PairPersistenceTable::default(),
        Some(2500.0),
    );

    // Warmup candidates using RawLog
    for (i, pool) in candidates.iter().enumerate() {
        let raw = RawLog {
            block_hash: None,
            address: Some(format_address(pool)),
            topics: vec![format!("0x{}", hex::encode(V2_SYNC_TOPIC))],
            data: Some(format!("0x{}", hex::encode(sync_log_data(r0_seed, r1_seed)))),
            block_number: Some(serde_json::json!(100)),
            log_index: Some(serde_json::json!(i as u64 + 1)),
            transaction_index: Some(serde_json::json!(0)),
            transaction_hash: Some(format!("0x{:064x}", i + 1)),
            removed: Some(false),
            recv_ns: None,
            recv_wall: None,
            recv_wall_bits: None,
        };
        let decoded = raw.decode().unwrap();
        pl_best1.handle_log(&decoded);
    }

    let mut dec_w_best1 = std::io::BufWriter::new(File::create(&best1_decisions_path).unwrap());
    let mut corpus_best1 = CorpusWriter::new_with_writer(Vec::<u8>::new(), None).unwrap();
    let mut timing_buf_best1 = Vec::<u8>::new();
    let mut instr_best1 = ShadowInstr::new(
        &mut timing_buf_best1,
        false,
        0,
        SanityParams {
            max_gross_over_notional: 0.05,
            min_swaps_per_pool: 1,
        },
    );
    let mut lat_best1 = LatHists::new();

    let t_now_b1 = rh_hotpath::clock::mono_ns();
    let burst_node_log_b1 = NodeFullLog {
        recv_wall_bits: None,
        recv_ns: t_now_b1,
        parsed_ns: t_now_b1 + 1000,
        block: 101,
        tx_hash: [0x55u8; 32],
        tx_index: 0,
        log_index: 1,
        address: trigger_pool,
        topic0: V2_SYNC_TOPIC,
        removed: false,
        data_len: burst_data.len(),
        topics: vec![V2_SYNC_TOPIC],
        data: burst_data,
        block_hash: None,
    };

    let t0 = Instant::now();
    handle_node_log(
        &mut pl_best1,
        &mut corpus_best1,
        &mut dec_w_best1,
        &mut instr_best1,
        &mut lat_best1,
        &burst_node_log_b1,
        t_now_b1 + 2000,
    ).unwrap();
    let elapsed_best1 = t0.elapsed();
    dec_w_best1.flush().unwrap();
    drop(dec_w_best1);

    // 3. Verify Acceptance Criteria ① & ② with subset_checker
    let report = rh_replay::subset_checker::check_best1_subset_decisions_files(
        &all_decisions_path,
        &best1_decisions_path,
    ).expect("subset check failed to run");

    report.print_summary();
    assert!(report.is_success(), "Subset check failed: {:?}", report.first_error);
    assert_eq!(report.total_orders_all, 34);
    assert_eq!(report.total_orders_best1, 1);
    assert_eq!(report.dropped_orders_count, 33);
    assert_eq!(report.subset_violations, 0);
    assert_eq!(report.tie_rule_violations, 0);
    assert_eq!(report.byte_identity_violations, 0);

    // 4. Verify Acceptance Criterion ③: Latency comparison
    let p50_all = lat_all.recv_to_order.value_at_quantile(0.50);
    let p90_all = lat_all.recv_to_order.value_at_quantile(0.90);
    let p99_all = lat_all.recv_to_order.value_at_quantile(0.99);

    let p50_best1 = lat_best1.recv_to_order.value_at_quantile(0.50);
    let p90_best1 = lat_best1.recv_to_order.value_at_quantile(0.90);
    let p99_best1 = lat_best1.recv_to_order.value_at_quantile(0.99);

    println!();
    println!("=== ACCEPTANCE 3: BURST LATENCY (recv->order_built) BEFORE VS AFTER ===");
    println!("Mode 'all' (before):");
    println!("  handle_node_log total time:  {} us", elapsed_all.as_micros());
    println!("  recv->order p50:             {} us", p50_all);
    println!("  recv->order p90:             {} us", p90_all);
    println!("  recv->order p99:             {} us", p99_all);
    println!("Mode 'best1' (after):");
    println!("  handle_node_log total time:  {} us", elapsed_best1.as_micros());
    println!("  recv->order p50:             {} us", p50_best1);
    println!("  recv->order p90:             {} us", p90_best1);
    println!("  recv->order p99:             {} us", p99_best1);
    let reduction_pct = (1.0 - elapsed_best1.as_secs_f64() / elapsed_all.as_secs_f64()) * 100.0;
    println!("Reduction in handle_node_log:  {:.1}%", reduction_pct);
    println!("=======================================================================");
}

// ---------------------------------------------------------------------------------------------
// B3 fix round 1 (items 2/3/4): best1 semantics pinned by tests
// ---------------------------------------------------------------------------------------------

const BURST_BLOCK: u64 = 101;

fn sync_raw_log(pool: &[u8; 20], r0: U256, r1: U256, block: u64, log_index: u64) -> RawLog {
    RawLog {
        block_hash: None,
        address: Some(format_address(pool)),
        topics: vec![format!("0x{}", hex::encode(V2_SYNC_TOPIC))],
        data: Some(format!("0x{}", hex::encode(sync_log_data(r0, r1)))),
        block_number: Some(serde_json::json!(block)),
        log_index: Some(serde_json::json!(log_index)),
        transaction_index: Some(serde_json::json!(0)),
        transaction_hash: Some(format!("0x{:064x}", block * 1000 + log_index)),
        removed: Some(false),
        recv_ns: None,
        recv_wall: None,
        recv_wall_bits: None,
    }
}

/// Seeds `n` candidate pools at block 100 and returns (pipeline-ready watchlist, trigger, candidates).
/// Runs one burst log (trigger price 3000 vs 2000) at block 101, then (optionally) a second,
/// byte-identical Sync on the trigger pool in the same block. Returns the gate outcomes
/// of each log's signals plus the pipeline counters.
struct BurstRun {
    outcomes_log1: Vec<String>,
    outcomes_log2: Vec<String>,
    builds_log1: u64,
    builds_log2: u64,
    emitted: u64,
    suppressed: u64,
    max_cands: u64,
    stats_json: serde_json::Value,
}

fn run_burst_two_logs(mode: rh_replay::config::OrdersPerLog, n: usize) -> BurstRun {
    use rh_replay::pipeline::LogOutcome;
    let (wl, trigger_pool, candidates) = create_burst_fixture(n);
    let tmp = tempfile::tempdir().unwrap();
    let cfg = Config {
        out: tmp.path().to_path_buf(),
        clock: ClockMode::Live,
        min_net_profit_usd: 0.03,
        min_effective_excess_bps: 3.0,
        orders_per_log: mode,
        ..Default::default()
    };
    let mut pl = Pipeline::new(
        &cfg,
        &wl,
        None,
        TaxCache::default(),
        PairPersistenceTable::default(),
        Some(2500.0),
    );
    let eth_unit = U256::from(10).pow(U256::from(18));
    let usdc_unit = U256::from(10).pow(U256::from(6));
    let r0_seed = U256::from(100) * eth_unit;
    let r1_seed = U256::from(200_000) * usdc_unit;
    for (i, pool) in candidates.iter().enumerate() {
        pl.handle_log(&sync_raw_log(pool, r0_seed, r1_seed, 100, i as u64 + 1).decode().unwrap());
    }
    let r1_burst = U256::from(300_000) * usdc_unit;
    let signals_of = |o: LogOutcome| -> Vec<String> {
        match o {
            LogOutcome::Applied { signals, .. } => signals.into_iter().map(|s| s.gate_outcome).collect(),
            _ => panic!("burst log must be Applied"),
        }
    };
    let b0 = rh_replay::replay::build_shadow_order_calls();
    let o1 = signals_of(pl.handle_log(&sync_raw_log(&trigger_pool, r0_seed, r1_burst, BURST_BLOCK, 1).decode().unwrap()));
    let b1 = rh_replay::replay::build_shadow_order_calls();
    // identical state, same block, next log index
    let o2 = signals_of(pl.handle_log(&sync_raw_log(&trigger_pool, r0_seed, r1_burst, BURST_BLOCK, 2).decode().unwrap()));
    let b2 = rh_replay::replay::build_shadow_order_calls();
    BurstRun {
        outcomes_log1: o1,
        outcomes_log2: o2,
        builds_log1: b1 - b0,
        builds_log2: b2 - b1,
        emitted: pl.scheduler_stats.local2_orders_emitted,
        suppressed: pl.scheduler_stats.orders_suppressed_best1,
        max_cands: pl.scheduler_stats.best1_max_candidates_per_log,
        stats_json: serde_json::to_value(&pl.scheduler_stats).unwrap(),
    }
}

fn count(v: &[String], what: &str) -> usize {
    v.iter().filter(|s| s.as_str() == what).count()
}

/// Item 2 (kills mutant M3): in best1 mode only the winner reaches `build_shadow_order`;
/// in all mode every candidate does. Counted by the hook inside `build_shadow_order` itself.
#[test]
fn test_best1_non_winners_never_call_build_shadow_order() {
    use rh_replay::config::OrdersPerLog;
    const N: usize = 34;
    let best1 = run_burst_two_logs(OrdersPerLog::Best1, N);
    let all = run_burst_two_logs(OrdersPerLog::All, N);

    let n_orders_best1 = count(&best1.outcomes_log1, "order");
    let n_supp_best1 = count(&best1.outcomes_log1, "order_suppressed_best1");
    let n_orders_all = count(&all.outcomes_log1, "order");
    println!(
        "best1: outcomes={} orders={} suppressed={} builds={} | all: orders={} builds={}",
        best1.outcomes_log1.len(), n_orders_best1, n_supp_best1, best1.builds_log1, n_orders_all, all.builds_log1
    );
    // all mode: one build per order-candidate (fixture yields N candidates)
    assert_eq!(n_orders_all, N, "fixture must give {N} order candidates in all mode");
    assert_eq!(all.builds_log1, n_orders_all as u64, "all mode: builds == orders");
    // best1 mode: exactly one build, N-1 suppressed, and builds == emitted orders
    assert_eq!(n_orders_best1, 1);
    assert_eq!(n_supp_best1, N - 1);
    assert_eq!(
        best1.builds_log1, n_orders_best1 as u64,
        "best1 must build only the winner: builds={} orders={} suppressed={}",
        best1.builds_log1, n_orders_best1, n_supp_best1
    );
    assert_eq!(best1.emitted, 1);
}

/// Item 3 (kills mutant M4): suppressed signals mark `local2_last_quoted` like emitted orders
/// do, so a second log with unchanged state in the same block is deduped for ALL pairs
/// (winner and suppressed alike) -- identical to `all` mode's answer. No new order, no new build.
#[test]
fn test_best1_suppressed_signal_marks_dedup_like_all_mode() {
    use rh_replay::config::OrdersPerLog;
    const N: usize = 34;
    let best1 = run_burst_two_logs(OrdersPerLog::Best1, N);
    let all = run_burst_two_logs(OrdersPerLog::All, N);

    let dedup = "DEDUP_UNCHANGED_STATE";
    println!(
        "log2 best1: n={} dedup={} order={} builds={} | all: n={} dedup={} order={} builds={}",
        best1.outcomes_log2.len(), count(&best1.outcomes_log2, dedup), count(&best1.outcomes_log2, "order"), best1.builds_log2,
        all.outcomes_log2.len(), count(&all.outcomes_log2, dedup), count(&all.outcomes_log2, "order"), all.builds_log2,
    );
    // reference behaviour (all mode): every pair deduped on the repeat log
    assert_eq!(count(&all.outcomes_log2, dedup), N);
    // best1 must match all mode's later decisions exactly
    assert_eq!(best1.outcomes_log2, all.outcomes_log2, "later decisions must equal all mode");
    assert_eq!(count(&best1.outcomes_log2, dedup), N, "all {N} pairs (1 winner + {} suppressed) must be deduped", N - 1);
    assert_eq!(best1.builds_log2, 0, "no order may be rebuilt on unchanged state");
    assert_eq!(best1.emitted, 1, "only the first log's winner was ever emitted");
}

/// Item 4: suppressed count and per-log max candidates are counted and exported
/// (SchedulerStats is the `bootstrap_job_counts` block of metrics.json; main.rs also
/// mirrors both as top-level metrics.json keys).
#[test]
fn test_best1_suppressed_and_max_candidates_counters() {
    use rh_replay::config::OrdersPerLog;
    const N: usize = 34;
    let best1 = run_burst_two_logs(OrdersPerLog::Best1, N);
    let all = run_burst_two_logs(OrdersPerLog::All, N);
    println!(
        "best1: suppressed={} max_cands={} json_suppressed={} json_max={} | all: suppressed={} max_cands={}",
        best1.suppressed, best1.max_cands,
        best1.stats_json["orders_suppressed_best1"], best1.stats_json["best1_max_candidates_per_log"],
        all.suppressed, all.max_cands
    );
    assert_eq!(best1.suppressed, (N - 1) as u64);
    assert_eq!(best1.suppressed, count(&best1.outcomes_log1, "order_suppressed_best1") as u64);
    assert_eq!(best1.max_cands, N as u64);
    assert_eq!(best1.stats_json["orders_suppressed_best1"], serde_json::json!(N - 1));
    assert_eq!(best1.stats_json["best1_max_candidates_per_log"], serde_json::json!(N));
    // all mode never suppresses
    assert_eq!(all.suppressed, 0);
    assert_eq!(all.max_cands, 0);
}
