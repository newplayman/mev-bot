//! 3-Leg Triangular Arbitrage runner and evaluator for rh-engine.
//!
//! Provides `TriContext` which maintains a `TokenGraph` and evaluates cycles
//! triggered by touched pools at block boundaries under strict latency budgets.

use rh_core::types::format_address;
use rh_core::v2_math::V2FeeTable;
use rh_quote::prescreen::quote_units_to_usd_signed;
use rh_quote::tick_window::LocalTickWindow;
use rh_quote::types::{f64_to_u256_floor, SignedU256};
use rh_replay::pipeline::{pid_key, Pipeline, MEDIAN_GAS_USED};
use rh_replay::replay::to_quote_meta;
use rh_replay::types::{RuntimeWatchlist, USDG_ADDRESS, WETH_ADDRESS};
use rh_tri::cycle::enumerate_cycles;
use rh_tri::graph::{build_token_graph, TokenGraph};
use rh_tri::size::best_size_with_deadline;
use ruint::aliases::U256;
use hdrhistogram::Histogram;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeSet, HashMap};
use std::fs::File;
use std::io::Write;
use std::path::Path;
use std::time::{Duration, Instant};

pub const DEFAULT_MAX_CYCLES_PER_POOL: usize = 12;
pub const DEFAULT_MAX_RECORDS_PER_BLOCK: usize = 50;
pub const DEFAULT_TIME_BUDGET_US: u64 = 2000;
pub const GRID_TIERS_USD: [u64; 5] = [30, 100, 300, 1000, 3000];
pub const GAS_TAG: &str = "ESTIMATE";

#[derive(Clone, Debug)]
pub struct TriConfig {
    pub enable_tri: bool,
    pub max_cycles_per_pool: usize,
    pub max_records_per_block: usize,
    pub time_budget_us: u64,
}

impl Default for TriConfig {
    fn default() -> Self {
        Self {
            enable_tri: false,
            max_cycles_per_pool: DEFAULT_MAX_CYCLES_PER_POOL,
            max_records_per_block: DEFAULT_MAX_RECORDS_PER_BLOCK,
            time_budget_us: DEFAULT_TIME_BUDGET_US,
        }
    }
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct TriCycleJson {
    pub pools: [String; 3],
    pub tokens: [String; 4],
    pub zero_for_one: [bool; 3],
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct TriDecisionRecord {
    pub block: u64,
    pub block_ts: f64,
    pub trigger_pool: String,
    pub cycle: TriCycleJson,
    pub best_in: String,
    pub legs_out: [String; 3],
    pub gross_raw: String,
    pub gross_usd: Option<f64>,
    pub net_usd: Option<f64>,
    pub state_complete: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub state_incomplete_reason: Option<String>,
    pub hooked_skipped: usize,
    pub gas_estimate: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub block_arrival_mono_ns: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub decision_ready_mono_ns: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub block_arrival_to_decision_ms: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub arrival_source: Option<String>,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct TriMetricsStats {
    pub blocks: u64,
    pub cycles_enumerated: u64,
    pub quotes_evaluated: u64,
    pub state_incomplete_count: u64,
    pub total_decisions_produced: u64,
    pub hooked_excluded: usize,
    pub hooked_skipped_runtime: u64,
    pub budget_truncated_blocks: u64,
    pub records_truncated: u64,
}

pub struct TriContext {
    pub graph: TokenGraph,
    pub bases: Vec<[u8; 20]>,
    pub config: TriConfig,
    pub writer: Option<std::io::BufWriter<File>>,
    pub stats: TriMetricsStats,
    pub duration_hist: Histogram<u64>,
}

pub fn format_signed_u256(v: SignedU256) -> String {
    if v.mag == U256::ZERO {
        "0".to_string()
    } else if v.is_neg {
        format!("-{}", v.mag)
    } else {
        v.mag.to_string()
    }
}

impl TriContext {
    pub fn new(
        watchlist: &RuntimeWatchlist,
        v2_fee_table: Option<&V2FeeTable>,
        out_dir: &Path,
        config: TriConfig,
    ) -> anyhow::Result<Self> {
        let mut pool_metas = Vec::with_capacity(watchlist.pool_meta.len());
        for (pid, meta) in &watchlist.pool_meta {
            pool_metas.push(to_quote_meta(*pid, meta));
        }

        let graph = build_token_graph(&pool_metas, v2_fee_table, 3);
        let hooked_excluded = graph.stats.excluded_hooked_v4;

        let writer = if config.enable_tri {
            let p = out_dir.join("tri_decisions.jsonl");
            let f = File::create(p)?;
            Some(std::io::BufWriter::new(f))
        } else {
            None
        };

        let duration_hist = Histogram::<u64>::new_with_bounds(1, 60_000_000, 3)
            .unwrap_or_else(|_| Histogram::<u64>::new(3).unwrap());

        Ok(Self {
            graph,
            bases: vec![USDG_ADDRESS, WETH_ADDRESS],
            config,
            writer,
            stats: TriMetricsStats {
                hooked_excluded,
                ..Default::default()
            },
            duration_hist,
        })
    }

    pub fn on_block_end(
        &mut self,
        block: u64,
        block_ts: f64,
        touched_pools: &BTreeSet<String>,
        pl: &Pipeline<'_>,
    ) -> anyhow::Result<()> {
        self.on_block_end_with_arrival(block, block_ts, None, touched_pools, pl)
    }

    pub fn on_block_end_with_arrival(
        &mut self,
        block: u64,
        block_ts: f64,
        block_arrival_mono_ns: Option<u64>,
        touched_pools: &BTreeSet<String>,
        pl: &Pipeline<'_>,
    ) -> anyhow::Result<()> {
        if !self.config.enable_tri || touched_pools.is_empty() {
            return Ok(());
        }

        let block_start = Instant::now();
        let time_budget = Duration::from_micros(self.config.time_budget_us);
        let deadline = block_start.checked_add(time_budget).unwrap_or(block_start);
        let mut block_records: Vec<TriDecisionRecord> = Vec::new();
        let mut budget_hit = false;

        // Use only the engine's current local market references. Missing inputs
        // must not be disguised as observed values in an ESTIMATE.
        let eth_price = pl.market.eth_price_usd.filter(|v| v.is_finite() && *v > 0.0);
        let base_fee_wei = pl.market.base_fee_wei;
        let median_gas_3leg = (MEDIAN_GAS_USED as f64 * 1.5).round() as u64; // 712251

        for pool_str in touched_pools {
            if Instant::now() >= deadline {
                budget_hit = true;
                break;
            }

            // Find PoolQuoteMeta
            let meta_opt = self.graph.pools_by_id.values().find(|m| {
                pid_key(&m.pool).eq_ignore_ascii_case(pool_str)
                    || m.pool.to_hex().eq_ignore_ascii_case(pool_str)
            }).cloned();

            let meta = match meta_opt {
                Some(m) => m,
                None => {
                    // Check if it's a hooked pool in watchlist that was excluded at build
                    let is_hooked_v4 = pl.wl.pool_meta.iter().any(|(pid, pm)| {
                        (pid_key(pid).eq_ignore_ascii_case(pool_str)
                            || pid.to_hex().eq_ignore_ascii_case(pool_str))
                            && pm.is_v4
                            && pm.hooks.is_some()
                            && pm.hooks != Some([0u8; 20])
                    });
                    if is_hooked_v4 {
                        self.stats.hooked_skipped_runtime += 1;
                    }
                    continue;
                }
            };

            let cycles = enumerate_cycles(
                &self.graph,
                &meta,
                &self.bases,
                3,
                self.config.max_cycles_per_pool,
            );
            self.stats.cycles_enumerated += cycles.len() as u64;

            for cycle in cycles {
                if Instant::now() >= deadline {
                    budget_hit = true;
                    break;
                }

                // Check state completion across all 3 legs
                let mut state_complete = eth_price.is_some() && base_fee_wei.is_some();
                let mut incomplete_reason: Option<String> = None;
                if eth_price.is_none() || base_fee_wei.is_none() {
                    incomplete_reason = Some("MISSING_LOCAL_MARKET_REFERENCE".to_string());
                }
                let mut cycle_windows: HashMap<String, LocalTickWindow> = HashMap::new();

                for pid in &cycle.pools {
                    if !state_complete {
                        break;
                    }
                    let pm = match self.graph.pools_by_id.get(pid) {
                        Some(m) => m,
                        None => {
                            state_complete = false;
                            incomplete_reason = Some(format!("MISSING_POOL_META: {}", pid.to_hex()));
                            break;
                        }
                    };

                    if !pl.store.states.contains_key(pid) {
                        state_complete = false;
                        incomplete_reason = Some(format!("MISSING_POOL_STATE: {}", pid.to_hex()));
                        break;
                    }

                    if pm.is_v3 || pm.is_v4 {
                        let pkey = pid.to_hex().to_lowercase();
                        match pl.lss.windows.get(&pid_key(pid)) {
                            Some(w) => {
                                if !w.window.initialized {
                                    state_complete = false;
                                    let reason = if w.window.init_reason.is_empty() {
                                        "UNINITIALIZED".to_string()
                                    } else {
                                        w.window.init_reason.clone()
                                    };
                                    incomplete_reason = Some(format!(
                                        "LOCAL_STATE_NOT_INITIALIZED: {}",
                                        reason
                                    ));
                                    break;
                                } else {
                                    cycle_windows.insert(pkey, w.to_quote_window());
                                }
                            }
                            None => {
                                state_complete = false;
                                incomplete_reason = Some(format!("MISSING_WINDOW: {}", pid.to_hex()));
                                break;
                            }
                        }
                    }
                }

                let (best_in_str, legs_out, gross_raw, gross_usd, net_usd) = if !state_complete {
                    self.stats.state_incomplete_count += 1;
                    (
                        "0".to_string(),
                        ["0".into(), "0".into(), "0".into()],
                        "0".to_string(),
                        None,
                        None,
                    )
                } else {
                    let eth_price = eth_price.expect("state_complete requires ETH/USD");
                    let base_fee_wei = base_fee_wei.expect("state_complete requires gas reference");
                    let base = cycle.tokens[0];
                    let is_usdg = base == USDG_ADDRESS;
                    let grid: Vec<U256> = if is_usdg {
                        GRID_TIERS_USD
                            .iter()
                            .map(|&t| U256::from(t) * U256::from(1_000_000u64))
                            .collect()
                    } else {
                        GRID_TIERS_USD
                            .iter()
                            .map(|&t| {
                                let f = (t as f64 / eth_price) * 1e18;
                                f64_to_u256_floor(f)
                            })
                            .collect()
                    };

                    let (gas_cost_in_base, _gas_cost_usd) = if is_usdg {
                        let gas_usd = (median_gas_3leg as f64 * base_fee_wei as f64 / 1e18) * eth_price;
                        let gas_base = U256::from((gas_usd * 1e6).round() as u64);
                        (gas_base, gas_usd)
                    } else {
                        let gas_wei = U256::from(median_gas_3leg) * U256::from(base_fee_wei);
                        let gas_usd = (median_gas_3leg as f64 * base_fee_wei as f64 / 1e18) * eth_price;
                        (gas_wei, gas_usd)
                    };

                    let best = best_size_with_deadline(
                        &cycle,
                        &self.graph.pools_by_id,
                        &pl.store.states,
                        &cycle_windows,
                        Some(&pl.v2_fee_table),
                        &grid,
                        gas_cost_in_base,
                        8,
                        Some(deadline),
                    );
                    self.stats.quotes_evaluated += best.evals as u64;
                    if Instant::now() >= deadline {
                        budget_hit = true;
                    }

                    let decimals = if is_usdg { 6 } else { 18 };
                    let g_usd = quote_units_to_usd_signed(best.gross_profit, decimals, is_usdg, Some(eth_price));
                    let n_usd = quote_units_to_usd_signed(best.net_profit, decimals, is_usdg, Some(eth_price));

                    let l_out = match &best.quote {
                        Some(q) => [
                            q.leg_outs[0].to_string(),
                            q.leg_outs[1].to_string(),
                            q.leg_outs[2].to_string(),
                        ],
                        None => ["0".into(), "0".into(), "0".into()],
                    };

                    (
                        best.optimal_amount_in.to_string(),
                        l_out,
                        format_signed_u256(best.gross_profit),
                        g_usd,
                        n_usd,
                    )
                };

                let ready_mono_ns = rh_hotpath::clock::mono_ns();
                let record = TriDecisionRecord {
                    block,
                    block_ts,
                    trigger_pool: pool_str.clone(),
                    cycle: TriCycleJson {
                        pools: [
                            cycle.pools[0].to_hex(),
                            cycle.pools[1].to_hex(),
                            cycle.pools[2].to_hex(),
                        ],
                        tokens: [
                            format_address(&cycle.tokens[0]),
                            format_address(&cycle.tokens[1]),
                            format_address(&cycle.tokens[2]),
                            format_address(&cycle.tokens[3]),
                        ],
                        zero_for_one: cycle.zero_for_one,
                    },
                    best_in: best_in_str,
                    legs_out,
                    gross_raw,
                    gross_usd,
                    net_usd,
                    state_complete,
                    state_incomplete_reason: incomplete_reason,
                    hooked_skipped: self.stats.hooked_excluded + self.stats.hooked_skipped_runtime as usize,
                    gas_estimate: GAS_TAG.to_string(),
                    block_arrival_mono_ns,
                    decision_ready_mono_ns: Some(ready_mono_ns),
                    block_arrival_to_decision_ms: block_arrival_mono_ns.map(|arr| (ready_mono_ns.saturating_sub(arr) as f64) / 1_000_000.0),
                    arrival_source: Some("ws_event".to_string()),
                };
                block_records.push(record);
            }
        }

        if budget_hit {
            self.stats.budget_truncated_blocks += 1;
        }

        // Sort descending by net_usd
        block_records.sort_by(|a, b| match (a.net_usd, b.net_usd) {
            (Some(va), Some(vb)) => vb.partial_cmp(&va).unwrap_or(std::cmp::Ordering::Equal),
            (Some(_), None) => std::cmp::Ordering::Less,
            (None, Some(_)) => std::cmp::Ordering::Greater,
            (None, None) => std::cmp::Ordering::Equal,
        });

        // Truncate to max_records_per_block
        if block_records.len() > self.config.max_records_per_block {
            let excess = block_records.len() - self.config.max_records_per_block;
            self.stats.records_truncated += excess as u64;
            block_records.truncate(self.config.max_records_per_block);
        }

        if let Some(writer) = &mut self.writer {
            for rec in &block_records {
                let line = serde_json::to_string(rec)?;
                writer.write_all(line.as_bytes())?;
                writer.write_all(b"\n")?;
            }
            writer.flush()?;
        }

        let elapsed_us = block_start.elapsed().as_micros() as u64;
        let _ = self.duration_hist.record(elapsed_us.max(1));
        self.stats.blocks += 1;
        self.stats.total_decisions_produced += block_records.len() as u64;

        Ok(())
    }

    pub fn to_metrics_json(&self) -> serde_json::Value {
        let ratio = if self.stats.cycles_enumerated > 0 {
            self.stats.state_incomplete_count as f64 / self.stats.cycles_enumerated as f64
        } else {
            0.0
        };

        serde_json::json!({
            "blocks": self.stats.blocks,
            "cycles_enumerated": self.stats.cycles_enumerated,
            "quotes_evaluated": self.stats.quotes_evaluated,
            "state_incomplete_count": self.stats.state_incomplete_count,
            "state_incomplete_ratio": ratio,
            "hooked_excluded": self.stats.hooked_excluded,
            "hooked_skipped_runtime": self.stats.hooked_skipped_runtime,
            "total_hooked_skipped": self.stats.hooked_excluded + self.stats.hooked_skipped_runtime as usize,
            "budget_truncated_blocks": self.stats.budget_truncated_blocks,
            "records_truncated": self.stats.records_truncated,
            "total_truncated": self.stats.records_truncated + self.stats.budget_truncated_blocks,
            "total_decisions_produced": self.stats.total_decisions_produced,
            "block_duration_us": {
                "n": self.duration_hist.len(),
                "p50": if self.duration_hist.len() > 0 { Some(self.duration_hist.value_at_quantile(0.50)) } else { None },
                "p99": if self.duration_hist.len() > 0 { Some(self.duration_hist.value_at_quantile(0.99)) } else { None },
                "max": if self.duration_hist.len() > 0 { Some(self.duration_hist.max()) } else { None },
            }
        })
    }
}
