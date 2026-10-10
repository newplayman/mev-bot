use rh_core::amm_state::PoolState;
use rh_core::types::{parse_address, parse_b256, PoolId, Venue};
use rh_quote::tick_window::LocalTickWindow;
use rh_quote::types::PoolQuoteMeta;
use rh_tri::cycle::{enumerate_cycles, Cycle};
use rh_tri::graph::build_token_graph;
use rh_tri::size::best_size;
use ruint::aliases::U256;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};
use std::fs::File;
use std::io::{BufReader, BufWriter};

#[derive(Deserialize, Serialize)]
struct TxInput {
    pub tx_hash: String,
    pub segment: String,
    pub block_number: u64,
    pub qb: u64,
    pub trigger_evidence: Option<String>,
    pub opponent_pools: Vec<String>,
    pub opponent_tokens: Vec<String>,
    pub cycle_token: String,
    pub opponent_gross_usd: Option<f64>,
    pub opponent_gas_usd: Option<f64>,
    pub opponent_net_usd: Option<f64>,
    pub pool_metas: Vec<PoolMetaItem>,
    pub pool_states: Vec<PoolStateItem>,
    pub tick_windows: Vec<TickWindowItem>,
}

#[derive(Deserialize, Serialize)]
struct PoolMetaItem {
    pub pool_id: String,
    pub token0: String,
    pub token1: String,
    pub fee: Option<u32>,
    pub tick_spacing: Option<i32>,
    pub is_v2: bool,
    pub is_v3: bool,
    pub is_v4: bool,
}

#[derive(Deserialize, Serialize)]
struct PoolStateItem {
    pub pool_id: String,
    pub is_v3: bool,
    pub reserve0: Option<String>,
    pub reserve1: Option<String>,
    pub sqrt_price_x96: Option<String>,
    pub liquidity: Option<String>,
    pub tick: Option<i32>,
    pub resp_sha256: Option<String>,
    pub state_status: Option<String>,
}

#[derive(Deserialize, Serialize)]
struct TickWindowItem {
    pub pool_id: String,
    pub tick_spacing: i32,
    pub fee_pips: u32,
    pub initialized: bool,
    pub sqrt_price_x96: Option<String>,
    pub tick: Option<i32>,
    pub liquidity: Option<String>,
    pub min_observed_tick: i32,
    pub max_observed_tick: i32,
    pub ticks: Vec<(i32, String)>, // (tick, liquidity_net)
    pub state_status: Option<String>,
}

#[derive(Serialize)]
struct TxReplayOutput {
    pub tx_hash: String,
    pub segment: String,
    pub settle_block: u64,
    pub qb: u64,
    pub trigger_evidence: String,
    pub pools: Vec<String>,
    pub tokens: Vec<String>,
    pub cycles_enumerated: usize,
    pub discovery_status: String, // UNKNOWN (conditional diagnosis, no prior trigger evidence)
    pub state_status: String,    // SUPPORTED or UNSUPPORTED_STATE
    pub state_reasons: Vec<String>,
    pub quote_ok: bool,
    pub quote_reason: String,
    pub our_optimal_size: Option<String>,
    pub our_gross_raw: Option<String>,
    pub our_gross_unit_status: String,
    pub our_gross_is_pos: bool,
    pub our_gas_status: String,       // UNMODELED / ESTIMATE_ONLY
    pub our_net_status: String,       // UNKNOWN_NO_TRACE_OR_GAS_RECEIPT
    pub token_semantics_status: String,
    pub opponent_gross_usd: Option<f64>,
    pub opponent_gross_status: String,
    pub opponent_gas_usd: Option<f64>,
    pub opponent_net_usd: Option<f64>,
    pub opponent_net_status: String,  // INHERITED_ESTIMATE
    pub opponent_actual_net_usd: Option<f64>,
    pub opponent_actual_net_status: String,
    pub state_response_shas: Vec<String>,
}

fn parse_hex_20(s: &str) -> [u8; 20] {
    parse_address(s).unwrap_or([0u8; 20])
}

fn parse_hex_pool(s: &str) -> PoolId {
    let clean = s.strip_prefix("0x").unwrap_or(s);
    if clean.len() == 40 {
        PoolId::Address(parse_address(s).unwrap_or([0u8; 20]))
    } else {
        PoolId::V4(parse_b256(s).unwrap_or([0u8; 32]))
    }
}

fn parse_u256(s: &str) -> U256 {
    if s.starts_with("0x") {
        U256::from_str_radix(&s[2..], 16).unwrap_or(U256::ZERO)
    } else {
        U256::from_str_radix(s, 10).unwrap_or(U256::ZERO)
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 3 {
        eprintln!("Usage: {} <input_json> <output_json>", args[0]);
        std::process::exit(1);
    }
    let in_path = &args[1];
    let out_path = &args[2];

    let file = File::open(in_path).expect("failed to open input file");
    let reader = BufReader::new(file);
    let items: Vec<TxInput> = serde_json::from_reader(reader).expect("failed to parse json");

    let mut outputs = Vec::new();

    // Canonical Bases: USDG and WETH with verified on-chain addresses
    let canon_usdg = parse_hex_20("0x5fc5360d0400a0fd4f2af552add042d716f1d168"); // USDG (Global Dollar)
    let canon_weth = parse_hex_20("0x0bd7d308f8e1639fab988df18a8011f41eacad73"); // WETH

    for item in &items {
        let mut pool_metas = HashMap::new();
        let mut pool_meta_list = Vec::new();
        for pm in &item.pool_metas {
            let pid = parse_hex_pool(&pm.pool_id);
            let meta = PoolQuoteMeta {
                pool: pid,
                token0: parse_hex_20(&pm.token0),
                token1: parse_hex_20(&pm.token1),
                fee: pm.fee,
                is_v2: pm.is_v2,
                is_v3: pm.is_v3,
                is_v4: pm.is_v4,
                tick_spacing: pm.tick_spacing,
                hooks: None,
                factory: None,
                usd_volume: Some(1000.0),
                hook_tier: None,
                hook_model: None,
            };
            pool_metas.insert(pid, meta.clone());
            pool_meta_list.push(meta);
        }

        let mut states = HashMap::new();
        let mut state_shas = Vec::new();
        let mut any_unsupported_state = false;
        let mut state_reasons = Vec::new();

        for ps in &item.pool_states {
            let pid = parse_hex_pool(&ps.pool_id);
            if let Some(ref sha) = ps.resp_sha256 {
                state_shas.push(sha.clone());
            }
            if ps.state_status.as_deref().unwrap_or("").starts_with("UNSUPPORTED") {
                any_unsupported_state = true;
                state_reasons.push(format!("{}:{}", ps.pool_id, ps.state_status.as_deref().unwrap_or("UNKNOWN")));
            }

            let state = PoolState {
                pool: pid,
                venue: if ps.is_v3 { Venue::V3 } else { Venue::V2 },
                pair: ([0u8; 20], [0u8; 20]),
                price: 1.0,
                block_number: item.qb,
                tx_hash: None,
                log_index: None,
                updated_local_monotonic_ns: 0,
                updated_wall_utc: 0.0,
                reserve0: ps.reserve0.as_ref().map(|s| parse_u256(s)),
                reserve1: ps.reserve1.as_ref().map(|s| parse_u256(s)),
                sqrt_price_x96: ps.sqrt_price_x96.as_ref().map(|s| parse_u256(s)),
                liquidity: ps.liquidity.as_ref().map(|s| parse_u256(s)),
                tick: ps.tick,
                logs_in_block: 0,
                block_to_local_latency_ms: None,
                update_count: 1,
                tx_index: None,
                v4_swap_fee_zfo: None,
                v4_swap_fee_ofz: None,
                reserve_source_tx: None,
                reserve_source_log_index: None,
                reserve_source_block: Some(item.qb),
            };
            states.insert(pid, state);
        }

        let mut windows = HashMap::new();
        for tw in &item.tick_windows {
            if tw.state_status.as_deref().unwrap_or("").starts_with("UNSUPPORTED") || !tw.initialized {
                any_unsupported_state = true;
                if tw.state_status.as_deref().unwrap_or("").starts_with("UNSUPPORTED") {
                    state_reasons.push(format!("{}:{}", tw.pool_id, tw.state_status.as_deref().unwrap_or("UNKNOWN")));
                }
            }
            let mut ticks_map = BTreeMap::new();
            for (t, liq_net_str) in &tw.ticks {
                let liq_net = liq_net_str.parse::<i128>().unwrap_or(0);
                ticks_map.insert(*t, liq_net);
            }
            let win = LocalTickWindow {
                ticks: ticks_map,
                min_observed_tick: tw.min_observed_tick,
                max_observed_tick: tw.max_observed_tick,
                tick_spacing: tw.tick_spacing,
                fee_pips: tw.fee_pips,
                initialized: tw.initialized,
                last_refresh_block: Some(item.qb),
                last_refresh_monotonic_ns: None,
                init_reason: "rpc_storage_pinned".to_string(),
                sqrt_price_x96: tw.sqrt_price_x96.as_ref().map(|s| parse_u256(s)),
                tick: tw.tick,
                liquidity: tw.liquidity.as_ref().map(|s| parse_u256(s)),
                bootstrap_calls: 1,
                pinned_block: Some(item.qb),
                applied_event_max_block: item.qb,
                v4_protocol_fee: None,
                v4_lp_fee: None,
                onchain_fee_pips: Some(tw.fee_pips),
                onchain_fee_margin_pips: 0,
                onchain_fee_attempted: true,
                onchain_fee_required: false,
                fee_last_confirmed_monotonic_ns: None,
                fee_source: "onchain_fee()".to_string(),
                revision: 1,
            };
            windows.insert(tw.pool_id.clone(), win);
        }

        // Earlier checkpoint revisions sampled only a few nearby ticks and
        // mislabeled that narrow window complete. Keep the source checkpoint
        // immutable, but fail closed in the derived replay when a V3 pool has
        // no window or at most four initialized ticks.
        for pm in &item.pool_metas {
            if pm.is_v2 && pm.fee.is_none() {
                any_unsupported_state = true;
                state_reasons.push(format!("{}:UNSUPPORTED_V2_FEE_UNKNOWN", pm.pool_id));
            }
            if pm.is_v3 {
                let adequate = item.tick_windows.iter().any(|tw| {
                    tw.pool_id.eq_ignore_ascii_case(&pm.pool_id)
                        && tw.state_status.as_deref() == Some("SUPPORTED")
                        && tw.ticks.len() > 4
                });
                if !adequate {
                    any_unsupported_state = true;
                    state_reasons.push(format!("{}:UNSUPPORTED_V3_TICK_RANGE_INCOMPLETE", pm.pool_id));
                }
            }
        }

        // Build token graph from available pool metas
        let graph = build_token_graph(&pool_meta_list, None, 5);

        // Bases: cycle token + verified canonical USDG & WETH
        let mut bases = vec![canon_usdg, canon_weth];
        let item_cycle_tok = parse_hex_20(&item.cycle_token);
        if item_cycle_tok != [0u8; 20] && !bases.contains(&item_cycle_tok) {
            bases.push(item_cycle_tok);
        }

        let mut enumerated = Vec::new();
        let mut cycles_count = 0;
        if !pool_meta_list.is_empty() {
            let trigger_pool = &pool_meta_list[0];
            enumerated = enumerate_cycles(&graph, trigger_pool, &bases, 5, 20);
            cycles_count = enumerated.len();
        }

        // Reconstruct opponent cycle for conditional diagnosis
        let mut opp_pools = [PoolId::Address([0u8; 20]); 3];
        for (i, p) in item.opponent_pools.iter().enumerate() {
            if i < 3 {
                opp_pools[i] = parse_hex_pool(p);
            }
        }

        let opp_cycle_opt = if item.opponent_tokens.len() >= 4 {
            let mut toks = [[0u8; 20]; 4];
            for i in 0..4 {
                toks[i] = parse_hex_20(&item.opponent_tokens[i]);
            }
            if let (Some(m0), Some(m1), Some(m2)) = (
                pool_metas.get(&opp_pools[0]),
                pool_metas.get(&opp_pools[1]),
                pool_metas.get(&opp_pools[2]),
            ) {
                let p_metas = [m0.clone(), m1.clone(), m2.clone()];
                Cycle::try_new(p_metas, toks)
            } else {
                None
            }
        } else {
            None
        };

        let mut quote_ok = false;
        let mut quote_reason = "OK".to_string();
        let mut our_gross = None;
        let mut our_gross_is_pos = false;
        let mut our_opt_size = None;

        let overall_state_status = if any_unsupported_state {
            "UNSUPPORTED_STATE".to_string()
        } else {
            "SUPPORTED".to_string()
        };

        if overall_state_status == "UNSUPPORTED_STATE" {
            quote_reason = if state_reasons.is_empty() {
                "UNSUPPORTED_STATE_INCOMPLETE_TICKS".to_string()
            } else {
                format!("UNSUPPORTED_STATE:{}", state_reasons.join("|"))
            };
        } else if !enumerated.is_empty() {
            let grid = vec![
                U256::from(100_000_000_000_000_000u64),   // 0.1
                U256::from(500_000_000_000_000_000u64),   // 0.5
                U256::from(1_000_000_000_000_000_000u64), // 1.0
                U256::from(5_000_000_000_000_000_000u64), // 5.0
                U256::from(10_000_000_000_000_000_000u64), // 10.0
            ];
            let mut best_raw_profit: Option<(bool, U256)> = None;
            for candidate in &enumerated {
                let best_res = best_size(
                    candidate,
                    &pool_metas,
                    &states,
                    &windows,
                    None,
                    &grid,
                    U256::ZERO,
                    8,
                );
                if let Some(q) = best_res.quote {
                    let better = match best_raw_profit.as_ref() {
                        None => true,
                        Some((best_neg, _)) if *best_neg != q.gross_profit.is_neg => !q.gross_profit.is_neg,
                        Some((best_neg, best_mag)) if *best_neg => q.gross_profit.mag < *best_mag,
                        Some((_, best_mag)) => q.gross_profit.mag > *best_mag,
                    };
                    if better {
                        quote_ok = true;
                        best_raw_profit = Some((q.gross_profit.is_neg, q.gross_profit.mag));
                        our_gross_is_pos = !q.gross_profit.is_neg && !q.gross_profit.is_zero();
                        our_gross = Some(format!("{}{}", if q.gross_profit.is_neg { "-" } else { "" }, q.gross_profit.mag));
                        our_opt_size = Some(format!("{}", best_res.optimal_amount_in));
                    }
                }
            }
            if !quote_ok {
                quote_reason = "QUOTE_EVAL_FAILED".to_string();
            }
        } else {
            quote_reason = if opp_cycle_opt.is_some() { "NO_ENGINE_ENUMERATED_CANDIDATE" } else { "INVALID_CYCLE_FORM" }.to_string();
        }

        outputs.push(TxReplayOutput {
            tx_hash: item.tx_hash.clone(),
            segment: item.segment.clone(),
            settle_block: item.block_number,
            qb: item.qb,
            trigger_evidence: item.trigger_evidence.clone().unwrap_or_else(|| "NONE_PRE_SETTLE".to_string()),
            pools: item.opponent_pools.clone(),
            tokens: item.opponent_tokens.clone(),
            cycles_enumerated: cycles_count,
            discovery_status: "UNKNOWN".to_string(), // Conditional diagnosis; opponent tx is an ex-post hypothesis, no pre-settle trigger
            state_status: overall_state_status,
            state_reasons,
            quote_ok,
            quote_reason,
            our_optimal_size: our_opt_size,
            our_gross_raw: our_gross,
            our_gross_unit_status: "RAW_TOKEN_UNITS_UNKNOWN_DECIMALS_PRICE_TAX".to_string(),
            our_gross_is_pos,
            our_gas_status: "UNMODELED".to_string(),
            our_net_status: "UNKNOWN_NO_TRACE_OR_RECEIPT".to_string(),
            token_semantics_status: "UNKNOWN_DECIMALS_PRICE_TRANSFER_TAX".to_string(),
            opponent_gross_usd: item.opponent_gross_usd,
            opponent_gross_status: if item.opponent_gross_usd.is_some() { "INHERITED_ESTIMATE".to_string() } else { "UNKNOWN_MISSING_SOURCE_VALUE".to_string() },
            opponent_gas_usd: item.opponent_gas_usd,
            opponent_net_usd: item.opponent_net_usd,
            opponent_net_status: if item.opponent_net_usd.is_some() {
                "INHERITED_ESTIMATE".to_string()
            } else {
                "UNKNOWN_MISSING_SOURCE_VALUE".to_string()
            },
            opponent_actual_net_usd: None,
            opponent_actual_net_status: "UNKNOWN_NO_PER_TX_RECEIPT_PRICE_EXIT".to_string(),
            state_response_shas: state_shas,
        });
    }

    let out_file = File::create(out_path).expect("failed to create output file");
    let writer = BufWriter::new(out_file);
    serde_json::to_writer_pretty(writer, &outputs).expect("failed to write output json");
    println!("Processed {} replay records successfully.", outputs.len());
}
